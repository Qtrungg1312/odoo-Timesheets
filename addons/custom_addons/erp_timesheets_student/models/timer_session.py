from datetime import datetime, time, timedelta
import uuid

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class ErpTimesheetTimerSession(models.Model):
    _name = "erp.timesheet.timer.session"
    _description = "Timesheet Start/Stop Timer Session"
    _order = "id desc"

    name = fields.Char(
        string="Nội dung",
        required=True,
        default=lambda self: _("Phiên làm việc"),
    )
    user_id = fields.Many2one(
        "res.users",
        string="Người dùng",
        required=True,
        default=lambda self: self.env.user,
        index=True,
    )
    employee_id = fields.Many2one(
        "hr.employee",
        string="Nhân viên",
        compute="_compute_employee_id",
        store=True,
        readonly=False,
        index=True,
    )
    company_id = fields.Many2one(
        "res.company",
        string="Công ty",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    project_id = fields.Many2one(
        "project.project",
        string="Dự án",
        required=True,
        index=True,
    )
    task_id = fields.Many2one(
        "project.task",
        string="Công việc",
        index=True,
    )
    ts_billable = fields.Boolean(string="Tính phí", default=True)

    start_datetime = fields.Datetime(
        string="Bắt đầu",
        required=True,
        default=fields.Datetime.now,
    )
    stop_datetime = fields.Datetime(
        string="Kết thúc",
        readonly=True,
        copy=False,
    )
    state = fields.Selection(
        [
            ("running", "Đang chạy"),
            ("stopped", "Đã dừng"),
            ("cancelled", "Đã hủy"),
        ],
        string="Trạng thái",
        default="running",
        required=True,
        index=True,
    )

    stop_token = fields.Char(string="Stop Token", copy=False, index=True)
    timesheet_id = fields.Many2one(
        "account.analytic.line",
        string="Dòng giờ công chính",
        readonly=True,
        copy=False,
    )
    timesheet_ids = fields.One2many(
        "account.analytic.line",
        "ts_timer_session_id",
        string="Các dòng giờ công",
        readonly=True,
    )

    def init(self):
        super().init()
        self.env.cr.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS erp_ts_timer_one_running_per_user
            ON erp_timesheet_timer_session (user_id)
            WHERE state = 'running'
            """
        )
        self.env.cr.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS erp_ts_timer_unique_stop_token
            ON erp_timesheet_timer_session (stop_token)
            WHERE stop_token IS NOT NULL
            """
        )

    @api.depends("user_id", "company_id")
    def _compute_employee_id(self):
        Employee = self.env["hr.employee"].sudo()
        for rec in self:
            domain = [("user_id", "=", rec.user_id.id)]
            if rec.company_id:
                domain.append(("company_id", "=", rec.company_id.id))
            emp = Employee.search(domain, limit=1)
            if not emp and rec.user_id:
                emp = Employee.search([("user_id", "=", rec.user_id.id)], limit=1)
            rec.employee_id = emp.id if emp else False

    @api.model
    def _validate_project_and_task(self, project, task, user):
        if not project or not project.exists():
            raise ValidationError(_("Phải chọn dự án hợp lệ!"))
        if not project.allow_timesheets:
            raise ValidationError(_("Dự án này không bật chức năng ghi giờ công!"))
        if project.company_id and project.company_id not in user.company_ids:
            raise AccessError(_("Bạn không thuộc công ty của dự án này!"))
        if task:
            if task.project_id and task.project_id != project:
                raise ValidationError(_("Công việc không thuộc dự án đã chọn!"))
            is_admin = self.env.is_superuser() or user.has_group("hr_timesheet.group_timesheet_manager")
            if not is_admin and project.user_id != user:
                if task.user_ids and user not in task.user_ids:
                    raise AccessError(_("Nhân viên không được phân công vào công việc này!"))
                if (
                    project.privacy_visibility == "followers"
                    and user.partner_id not in project.message_partner_ids
                ):
                    raise AccessError(_("Nhân viên không có quyền truy cập dự án riêng tư này!"))

    @api.constrains("project_id", "task_id", "user_id")
    def _check_session_project_task(self):
        for rec in self:
            self._validate_project_and_task(rec.project_id, rec.task_id, rec.user_id)

    @api.model_create_multi
    def create(self, vals_list):
        is_admin = self.env.is_superuser() or self.env.user.has_group("hr_timesheet.group_timesheet_manager")
        for vals in vals_list:
            target_user_id = vals.get("user_id") or self.env.user.id
            if not is_admin and target_user_id != self.env.user.id:
                raise AccessError(_("Bạn chỉ có thể tạo phiên timer cho chính mình!"))
            self.env.cr.execute("SELECT id FROM res_users WHERE id = %s FOR UPDATE", [target_user_id])
            if (vals.get("state") or "running") == "running":
                running = self.sudo().search([("user_id", "=", target_user_id), ("state", "=", "running")], limit=1)
                if running:
                    raise ValidationError(_("Bạn đang có một phiên timer đang chạy, hãy dừng trước khi tạo phiên mới!"))
            if not vals.get("company_id") and vals.get("project_id"):
                proj = self.env["project.project"].browse(vals["project_id"])
                if proj.company_id:
                    vals["company_id"] = proj.company_id.id
        return super().create(vals_list)

    @api.model
    def action_get_or_start_timer(self, project_id, task_id=False, name=False, ts_billable=True):
        user = self.env.user
        # Khóa dòng user để hai tab bấm Start đồng thời phải xếp hàng tuần tự
        self.env.cr.execute("SELECT id FROM res_users WHERE id = %s FOR UPDATE", (user.id,))

        existing = self.search([("user_id", "=", user.id), ("state", "=", "running")], order="id desc", limit=1)
        if existing:
            return {
                "session_id": existing.id,
                "state": existing.state,
                "start_datetime": fields.Datetime.to_string(existing.start_datetime),
                "timesheet_id": existing.timesheet_id.id or False,
                "reused": True,
            }

        project = self.env["project.project"].browse(project_id)
        task = self.env["project.task"].browse(task_id) if task_id else self.env["project.task"]
        self._validate_project_and_task(project, task, user)

        session = self.create({
            "name": (name or "").strip() or _("Phiên làm việc"),
            "user_id": user.id,
            "company_id": project.company_id.id or self.env.company.id,
            "project_id": project.id,
            "task_id": task.id if task else False,
            "ts_billable": bool(ts_billable),
            "start_datetime": fields.Datetime.now(),
            "state": "running",
        })
        return {
            "session_id": session.id,
            "state": session.state,
            "start_datetime": fields.Datetime.to_string(session.start_datetime),
            "timesheet_id": False,
            "reused": False,
        }

    def _split_utc_segments_by_local_day(self, start_utc, end_utc):
        """Tách khoảng [start_utc, end_utc) theo 00:00 múi giờ người dùng (G0)."""
        tz_name = self.env.user.tz or "Asia/Ho_Chi_Minh"
        try:
            user_tz = pytz.timezone(tz_name)
        except Exception:
            user_tz = pytz.UTC

        start_aware = pytz.UTC.localize(start_utc)
        end_aware = pytz.UTC.localize(end_utc)
        cur_utc = start_aware

        segments = []
        while cur_utc < end_aware:
            cur_local = cur_utc.astimezone(user_tz)
            next_day = cur_local.date() + timedelta(days=1)
            next_midnight_local = user_tz.localize(datetime.combine(next_day, time.min))
            next_midnight_utc = next_midnight_local.astimezone(pytz.UTC)
            seg_end_utc = min(end_aware, next_midnight_utc)
            segments.append((
                cur_utc.replace(tzinfo=None),
                seg_end_utc.replace(tzinfo=None),
                cur_local.date(),
            ))
            cur_utc = seg_end_utc
        return segments

    def action_stop_timer(self, stop_token=None, stop_dt=None):
        self.ensure_one()
        is_admin = self.env.is_superuser() or self.env.user.has_group("hr_timesheet.group_timesheet_manager")
        if self.user_id != self.env.user and not is_admin:
            raise AccessError(_("Bạn chỉ có thể dừng timer của chính mình!"))

        self.env.flush_all()
        self.env.cr.execute(
            """
            SELECT state, timesheet_id, stop_token
            FROM erp_timesheet_timer_session
            WHERE id = %s
            FOR UPDATE
            """,
            (self.id,),
        )
        row = self.env.cr.fetchone()
        if not row:
            raise UserError(_("Không tìm thấy phiên timer."))

        current_state, existing_ts_id, existing_token = row
        if current_state == "stopped" and existing_ts_id:
            return {
                "session_id": self.id,
                "state": "stopped",
                "timesheet_id": existing_ts_id,
                "timesheet_ids": self.timesheet_ids.ids,
                "stop_token": existing_token,
                "idempotent": True,
            }
        if current_state != "running":
            raise UserError(_("Chỉ có thể dừng phiên timer đang chạy."))

        if stop_token:
            dup = self.sudo().search([("stop_token", "=", stop_token), ("id", "!=", self.id)], limit=1)
            if dup:
                raise ValidationError(_("Mã stop_token đã được sử dụng cho một phiên khác!"))

        actual_stop_dt = fields.Datetime.to_datetime(stop_dt) if stop_dt else fields.Datetime.now()
        if actual_stop_dt < self.start_datetime:
            raise ValidationError(_("Thời điểm dừng không thể nhỏ hơn thời điểm bắt đầu!"))

        # Đảm bảo ts_end_datetime > ts_start_datetime kể cả khi test/bấm dừng trong cùng 1 giây
        total_seconds = (actual_stop_dt - self.start_datetime).total_seconds()
        effective_end_dt = actual_stop_dt if total_seconds >= 1 else (self.start_datetime + timedelta(seconds=1))

        segments = self._split_utc_segments_by_local_day(self.start_datetime, effective_end_dt)
        AnalyticLine = self.env["account.analytic.line"]
        created_lines = self.env["account.analytic.line"]

        for seg_start, seg_end, work_date in segments:
            line = AnalyticLine.create({
                "name": self.name,
                "date": work_date,
                "project_id": self.project_id.id,
                "task_id": self.task_id.id if self.task_id else False,
                "employee_id": self.employee_id.id if self.employee_id else False,
                "user_id": self.user_id.id,
                "company_id": self.company_id.id,
                "ts_start_datetime": seg_start,
                "ts_end_datetime": seg_end,
                "ts_billable": self.ts_billable,
                "ts_timer_session_id": self.id,
            })
            created_lines |= line

        final_token = stop_token or str(uuid.uuid4())
        self.write({
            "state": "stopped",
            "stop_datetime": effective_end_dt,
            "stop_token": final_token,
            "timesheet_id": created_lines[0].id,
        })
        self.env.flush_all()
        return {
            "session_id": self.id,
            "state": "stopped",
            "timesheet_id": created_lines[0].id,
            "timesheet_ids": created_lines.ids,
            "stop_token": final_token,
            "idempotent": False,
        }

    def action_stop_from_ui(self):
        for rec in self:
            rec.action_stop_timer()
        return True

    def action_cancel_timer(self):
        is_admin = self.env.is_superuser() or self.env.user.has_group("hr_timesheet.group_timesheet_manager")
        for rec in self:
            if rec.user_id != self.env.user and not is_admin:
                raise AccessError(_("Bạn chỉ có thể hủy timer của chính mình!"))
            if rec.state != "running":
                raise UserError(_("Chỉ có thể hủy phiên timer đang chạy."))
            rec.write({
                "state": "cancelled",
                "stop_datetime": fields.Datetime.now(),
            })
        return True
