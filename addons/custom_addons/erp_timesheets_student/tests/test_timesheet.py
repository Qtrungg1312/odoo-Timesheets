from datetime import date, datetime, timedelta

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase, new_test_user


@tagged("post_install", "-at_install")
class TestTimesheetStudent(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company_a = cls.env.company
        company_vals = {"name": "Company B Test"}
        for lead_field in ("security_lead", "po_lead", "manufacturing_lead"):
            if lead_field in cls.env["res.company"]._fields:
                company_vals[lead_field] = 0.0
        cls.company_b = cls.env["res.company"].create(company_vals)

        cls.user_emp_a = new_test_user(
            cls.env,
            login="ts_emp_a",
            groups="erp_timesheets_student.group_ts_employee",
            company_id=cls.company_a.id,
            company_ids=[(6, 0, [cls.company_a.id])],
        )
        cls.user_emp_a2 = new_test_user(
            cls.env,
            login="ts_emp_a2",
            groups="erp_timesheets_student.group_ts_employee",
            company_id=cls.company_a.id,
            company_ids=[(6, 0, [cls.company_a.id])],
        )
        cls.user_pm_a = new_test_user(
            cls.env,
            login="ts_pm_a",
            groups="erp_timesheets_student.group_ts_pm",
            company_id=cls.company_a.id,
            company_ids=[(6, 0, [cls.company_a.id])],
        )
        cls.user_pm_other = new_test_user(
            cls.env,
            login="ts_pm_other",
            groups="erp_timesheets_student.group_ts_pm",
            company_id=cls.company_a.id,
            company_ids=[(6, 0, [cls.company_a.id])],
        )
        cls.user_aggregator = new_test_user(
            cls.env,
            login="ts_aggregator",
            groups="erp_timesheets_student.group_ts_aggregator",
            company_id=cls.company_a.id,
            company_ids=[(6, 0, [cls.company_a.id])],
        )
        cls.user_emp_b = new_test_user(
            cls.env,
            login="ts_emp_b",
            groups="erp_timesheets_student.group_ts_employee",
            company_id=cls.company_b.id,
            company_ids=[(6, 0, [cls.company_b.id])],
        )

        cls.emp_a = cls.env["hr.employee"].create({
            "name": "Nhân viên A",
            "user_id": cls.user_emp_a.id,
            "company_id": cls.company_a.id,
        })
        cls.emp_a2 = cls.env["hr.employee"].create({
            "name": "Nhân viên A2",
            "user_id": cls.user_emp_a2.id,
            "company_id": cls.company_a.id,
        })
        cls.emp_b = cls.env["hr.employee"].create({
            "name": "Nhân viên B (Cty B)",
            "user_id": cls.user_emp_b.id,
            "company_id": cls.company_b.id,
        })

        cls.project_a = cls.env["project.project"].create({
            "name": "Dự án A",
            "allow_timesheets": True,
            "user_id": cls.user_pm_a.id,
            "company_id": cls.company_a.id,
        })
        cls.project_other = cls.env["project.project"].create({
            "name": "Dự án Khác",
            "allow_timesheets": True,
            "user_id": cls.user_pm_other.id,
            "company_id": cls.company_a.id,
        })
        cls.project_b = cls.env["project.project"].create({
            "name": "Dự án Công ty B",
            "allow_timesheets": True,
            "company_id": cls.company_b.id,
        })

        cls.task_a = cls.env["project.task"].create({
            "name": "Task A (Assigned to A)",
            "project_id": cls.project_a.id,
            "user_ids": [(6, 0, [cls.user_emp_a.id])],
        })
        cls.task_b = cls.env["project.task"].create({
            "name": "Task B (Company B)",
            "project_id": cls.project_b.id,
            "user_ids": [(6, 0, [cls.user_emp_b.id])],
        })

    def _create_line(self, user, employee, project, task, start_str, end_str, name="Làm việc"):
        return self.env["account.analytic.line"].with_user(user).create({
            "name": name,
            "project_id": project.id,
            "task_id": task.id,
            "employee_id": employee.id,
            "ts_start_datetime": datetime.strptime(start_str, "%Y-%m-%d %H:%M:%S"),
            "ts_end_datetime": datetime.strptime(end_str, "%Y-%m-%d %H:%M:%S"),
            "company_id": project.company_id.id,
        })

    def test_01_adjacent_intervals_allowed(self):
        """T08: 09:00-10:00 và 10:00-11:00 tiếp giáp hợp lệ, tổng = 2.0h"""
        l1 = self._create_line(
            self.user_emp_a, self.emp_a, self.project_a, self.task_a,
            "2026-12-15 09:00:00", "2026-12-15 10:00:00", "Ca sáng 1",
        )
        l2 = self._create_line(
            self.user_emp_a, self.emp_a, self.project_a, self.task_a,
            "2026-12-15 10:00:00", "2026-12-15 11:00:00", "Ca sáng 2",
        )
        self.assertAlmostEqual(l1.unit_amount + l2.unit_amount, 2.0, places=2)
        self.assertEqual(l1.ts_version, 1)
        self.assertEqual(l1.ts_review_state, "draft")

    def test_02_overlapping_intervals_rejected(self):
        """T08: 09:00-10:10 trùng với 10:00-11:00 phải bị chặn, tổng cũ giữ nguyên"""
        l1 = self._create_line(
            self.user_emp_a, self.emp_a, self.project_a, self.task_a,
            "2026-12-16 09:00:00", "2026-12-16 10:10:00", "Ca 1",
        )
        before_total = sum(
            self.env["account.analytic.line"].search([
                ("employee_id", "=", self.emp_a.id),
                ("ts_start_datetime", ">=", "2026-12-16 00:00:00"),
                ("ts_end_datetime", "<=", "2026-12-16 23:59:59"),
            ]).mapped("unit_amount")
        )
        with self.assertRaises(ValidationError):
            self._create_line(
                self.user_emp_a, self.emp_a, self.project_a, self.task_a,
                "2026-12-16 10:00:00", "2026-12-16 11:00:00", "Ca 2 trùng",
            )
        after_total = sum(
            self.env["account.analytic.line"].search([
                ("employee_id", "=", self.emp_a.id),
                ("ts_start_datetime", ">=", "2026-12-16 00:00:00"),
                ("ts_end_datetime", "<=", "2026-12-16 23:59:59"),
            ]).mapped("unit_amount")
        )
        self.assertAlmostEqual(before_total, after_total, places=4)
        self.assertTrue(l1.exists())

    def test_03_negative_hours_unassigned_task_and_locked_period(self):
        """T08: Chặn giờ âm, task sai quyền và kỳ khóa ở máy chủ"""
        with self.assertRaises(ValidationError):
            self.env["account.analytic.line"].with_user(self.user_emp_a).create({
                "name": "Giờ âm",
                "project_id": self.project_a.id,
                "task_id": self.task_a.id,
                "employee_id": self.emp_a.id,
                "unit_amount": -1.0,
            })

        # Nhân viên A2 không được phân công vào task_a
        with self.assertRaises(AccessError):
            self._create_line(
                self.user_emp_a2, self.emp_a2, self.project_a, self.task_a,
                "2026-12-17 09:00:00", "2026-12-17 10:00:00", "Task sai quyền",
            )

        # Kỳ đã khóa phải bị chặn khi tạo
        with self.assertRaises(ValidationError):
            self.env["account.analytic.line"].with_user(self.user_emp_a).create({
                "name": "Kỳ khóa",
                "project_id": self.project_a.id,
                "task_id": self.task_a.id,
                "employee_id": self.emp_a.id,
                "unit_amount": 1.0,
                "ts_period_locked": True,
            })

    def test_04_role_matrix_and_pm_scope(self):
        """T09: Ma trận Nhân viên, Quản lý dự án, Người tổng hợp"""
        line = self._create_line(
            self.user_emp_a, self.emp_a, self.project_a, self.task_a,
            "2026-12-18 09:00:00", "2026-12-18 10:00:00", "Dòng cần duyệt",
        )
        line.with_user(self.user_emp_a).action_submit(expected_version=1)
        self.assertEqual(line.ts_review_state, "submitted")
        self.assertEqual(line.ts_version, 2)

        # Nhân viên không thể tự duyệt
        with self.assertRaises(AccessError):
            line.with_user(self.user_emp_a).action_approve(expected_version=2)

        # Người tổng hợp đọc được nhưng không thể sửa hoặc duyệt
        agg_read = line.with_user(self.user_aggregator).read(["name"])
        self.assertEqual(agg_read[0]["name"], "Dòng cần duyệt")
        with self.assertRaises(AccessError):
            line.with_user(self.user_aggregator).write({"name": "Sửa trái phép"})
        with self.assertRaises(AccessError):
            line.with_user(self.user_aggregator).action_approve(expected_version=2)

        # PM dự án khác không thể duyệt chéo dự án
        with self.assertRaises(AccessError):
            line.with_user(self.user_pm_other).action_approve(expected_version=2)

        # Đúng PM phụ trách duyệt thành công
        line.with_user(self.user_pm_a).action_approve(expected_version=2)
        self.assertEqual(line.ts_review_state, "approved")
        self.assertEqual(line.ts_version, 3)

    def test_05_multi_company_isolation(self):
        """T09: Kiểm tra cô lập hai công ty"""
        line_b = self._create_line(
            self.user_emp_b, self.emp_b, self.project_b, self.task_b,
            "2026-12-19 09:00:00", "2026-12-19 10:00:00", "Dòng công ty B",
        )
        with self.assertRaises(AccessError):
            line_b.with_user(self.user_emp_a).read(["name"])
        with self.assertRaises(AccessError):
            line_b.with_user(self.user_aggregator).read(["name"])

    def test_06_optimistic_version_lock(self):
        """T09: Ngăn ghi đè phiên bản mới (ts_version)"""
        line = self._create_line(
            self.user_emp_a, self.emp_a, self.project_a, self.task_a,
            "2026-12-20 09:00:00", "2026-12-20 10:00:00", "Bản v1",
        )
        self.assertEqual(line.ts_version, 1)

        # Nhân viên sửa sang v2
        line.with_user(self.user_emp_a).write({"name": "Bản v2"})
        self.assertEqual(line.ts_version, 2)

        # Gửi với expected_ts_version=1 cũ phải bị chặn
        with self.assertRaises(ValidationError):
            line.with_user(self.user_emp_a).write({
                "name": "Ghi đè cũ",
                "expected_ts_version": 1,
            })
        self.assertEqual(line.name, "Bản v2")
        self.assertEqual(line.ts_version, 2)

    def test_07_timer_start_reload_and_idempotent_stop(self):
        """T10: Reload vẫn giữ timer và dừng từ hai tab chỉ tạo 1 dòng giờ công"""
        Timer = self.env["erp.timesheet.timer.session"].with_user(self.user_emp_a)
        start_res1 = Timer.action_get_or_start_timer(
            self.project_a.id, self.task_a.id, "Làm tính năng Timer"
        )
        self.assertFalse(start_res1["reused"])
        self.assertEqual(start_res1["state"], "running")

        # Giả lập reload / mở tab 2 gọi lại Start -> dùng lại đúng phiên cũ
        start_res2 = Timer.action_get_or_start_timer(
            self.project_a.id, self.task_a.id, "Tab 2"
        )
        self.assertTrue(start_res2["reused"])
        self.assertEqual(start_res2["session_id"], start_res1["session_id"])

        session = Timer.browse(start_res1["session_id"])
        stop_dt = session.start_datetime + timedelta(hours=1)

        # Tab 1 bấm Stop
        stop_res1 = session.action_stop_timer(stop_token="tok-tab-1", stop_dt=stop_dt)
        self.assertFalse(stop_res1["idempotent"])
        self.assertEqual(stop_res1["state"], "stopped")

        # Tab 2 bấm Stop lặp lại -> trả lại đúng dòng cũ, không tạo thêm
        stop_res2 = session.action_stop_timer(stop_token="tok-tab-2", stop_dt=stop_dt)
        self.assertTrue(stop_res2["idempotent"])
        self.assertEqual(stop_res2["timesheet_id"], stop_res1["timesheet_id"])
        self.assertEqual(len(session.timesheet_ids), 1)
        self.assertAlmostEqual(session.timesheet_id.unit_amount, 1.0, places=2)

    def test_08_timer_one_running_and_cancel(self):
        """T10: Chặn tạo 2 timer running trực tiếp, hủy xong mới được chạy tiếp"""
        Timer = self.env["erp.timesheet.timer.session"].with_user(self.user_emp_a)
        s1 = Timer.create({
            "name": "Phiên 1",
            "project_id": self.project_a.id,
            "task_id": self.task_a.id,
        })
        with self.assertRaises(ValidationError):
            Timer.create({
                "name": "Phiên 2",
                "project_id": self.project_a.id,
                "task_id": self.task_a.id,
            })

        s1.action_cancel_timer()
        self.assertEqual(s1.state, "cancelled")

        s2 = Timer.create({
            "name": "Phiên mới sau hủy",
            "project_id": self.project_a.id,
            "task_id": self.task_a.id,
        })
        self.assertEqual(s2.state, "running")

    def test_09_timer_permission_and_company_isolation(self):
        """T10: Chặn Start task sai quyền, chặn người khác dừng timer và cô lập công ty"""
        with self.assertRaises(AccessError):
            self.env["erp.timesheet.timer.session"].with_user(self.user_emp_a2).action_get_or_start_timer(
                self.project_a.id, self.task_a.id, "Sai quyền task"
            )

        res_b = self.env["erp.timesheet.timer.session"].with_user(self.user_emp_b).action_get_or_start_timer(
            self.project_b.id, self.task_b.id, "Timer công ty B"
        )
        session_b = self.env["erp.timesheet.timer.session"].browse(res_b["session_id"])

        with self.assertRaises(AccessError):
            session_b.with_user(self.user_emp_a).read(["name"])
        with self.assertRaises(AccessError):
            session_b.with_user(self.user_emp_a2).action_stop_timer()

    def test_10_timer_midnight_split(self):
        """T10: Ca qua nửa đêm 00:00 (23:30 - 00:30 giờ VN) tách thành 2 dòng theo ngày"""
        self.user_emp_a.tz = "Asia/Ho_Chi_Minh"
        Timer = self.env["erp.timesheet.timer.session"].with_user(self.user_emp_a)
        # 23:30 VN (UTC+7) = 16:30 UTC; 00:30 VN hôm sau = 17:30 UTC
        start_utc = datetime(2026, 12, 21, 16, 30, 0)
        stop_utc = datetime(2026, 12, 21, 17, 30, 0)

        session = Timer.create({
            "name": "Ca trực qua đêm",
            "project_id": self.project_a.id,
            "task_id": self.task_a.id,
            "start_datetime": start_utc,
        })
        res = session.action_stop_timer(stop_dt=stop_utc)
        self.assertEqual(len(res["timesheet_ids"]), 2)

        lines = session.timesheet_ids.sorted("ts_start_datetime")
        self.assertEqual(lines[0].date, date(2026, 12, 21))
        self.assertEqual(lines[1].date, date(2026, 12, 22))
        self.assertAlmostEqual(lines[0].unit_amount, 0.5, places=2)
        self.assertAlmostEqual(lines[1].unit_amount, 0.5, places=2)

    def test_11_timer_subsecond_stop_rounds_to_min(self):
        """T10: Bấm dừng ngay (< 1 giây) vẫn hợp lệ và làm tròn tối thiểu 1 phút"""
        Timer = self.env["erp.timesheet.timer.session"].with_user(self.user_emp_a)
        session = Timer.create({
            "name": "Bấm dừng nhanh",
            "project_id": self.project_a.id,
            "task_id": self.task_a.id,
        })
        res = session.action_stop_timer(stop_dt=session.start_datetime)
        self.assertEqual(res["state"], "stopped")
        self.assertGreater(session.timesheet_id.unit_amount, 0)
        self.assertAlmostEqual(session.timesheet_id.unit_amount, round(1 / 60.0, 4), places=4)

    def _review_line(self):
        return self._create_line(
            self.user_emp_a, self.emp_a, self.project_a, self.task_a,
            "2026-12-15 09:00:00", "2026-12-15 10:00:00",
        )

    def test_review_12_minimum(self):
        lines = self.env["account.analytic.line"].with_user(self.user_emp_a)
        vals = {
            "name": "Minimum", "project_id": self.project_a.id,
            "task_id": self.task_a.id, "employee_id": self.emp_a.id,
        }
        with self.assertRaises(ValidationError):
            lines.create(dict(vals, unit_amount=0.005))
        line = lines.create(dict(vals, unit_amount=0.01))
        self.assertAlmostEqual(line.unit_amount, 0.01)
        with self.assertRaises(ValidationError):
            line.write({"unit_amount": 0.005})

    def test_review_13_submitted_edit(self):
        line = self._review_line()
        line.action_submit(expected_version=1)
        with self.assertRaises(ValidationError):
            line.write({"name": "Edited after submit"})
        self.assertEqual(line.ts_review_state, "submitted")
        line.with_user(self.user_pm_a).action_reject(reason="Recheck", expected_version=2)
        line.write({"name": "Revised work"})
        line.action_submit(expected_version=4)
        self.assertEqual(line.ts_version, 5)

    def test_review_14_submitted_delete(self):
        line = self._review_line()
        line.action_submit(expected_version=1)
        with self.assertRaises(ValidationError):
            line.unlink()
        self.assertTrue(line.exists())

    def test_review_15_duration_consistency(self):
        line = self._review_line()
        line.write({"unit_amount": 8})
        self.assertAlmostEqual(line.unit_amount, 1.0)
        line.write({"ts_end_datetime": datetime(2026, 12, 15, 10, 30)})
        self.assertAlmostEqual(line.unit_amount, 1.5)

    def test_review_16_timer_cancel_no_line(self):
        timer = self.env["erp.timesheet.timer.session"].with_user(self.user_emp_a)
        session = timer.create({"project_id": self.project_a.id, "task_id": self.task_a.id})
        session.action_cancel_timer()
        self.assertFalse(session.timesheet_ids)

    def test_review_17_manual_end_before_start(self):
        with self.assertRaises(ValidationError):
            self._create_line(
                self.user_emp_a, self.emp_a, self.project_a, self.task_a,
                "2026-12-15 11:00:00", "2026-12-15 10:00:00",
            )

    def test_review_18_timer_61s(self):
        timer = self.env["erp.timesheet.timer.session"].with_user(self.user_emp_a)
        session = timer.create({
            "project_id": self.project_a.id, "task_id": self.task_a.id,
            "start_datetime": datetime(2026, 12, 15, 9, 0, 0),
        })
        session.action_stop_timer(stop_dt=datetime(2026, 12, 15, 9, 1, 1))
        self.assertAlmostEqual(session.timesheet_id.unit_amount, 2 / 60, places=4)
        session.timesheet_id.write({"unit_amount": 9})
        self.assertAlmostEqual(session.timesheet_id.unit_amount, 2 / 60, places=4)

    def test_review_19_approved_immutable(self):
        line = self._review_line()
        line.action_submit(expected_version=1)
        line.with_user(self.user_pm_a).action_approve(expected_version=2)
        with self.assertRaises(ValidationError):
            line.write({"name": "Edited after approval"})
