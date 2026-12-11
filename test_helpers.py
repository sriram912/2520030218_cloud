import os
import json
import tempfile
from datetime import datetime, timedelta, date

from sqlalchemy import event
from sqlalchemy.pool import StaticPool

from app import create_app, reset_rate_limiter
from models import (
    db, User, Student, Faculty, Course, Enrollment,
    AttendanceSession, AttendanceRecord, Assessment, Mark,
    Assignment, Submission
)


class IsolatedTestContext:
    """Builds an isolated SQLite-in-memory Flask test app + temp upload folders."""

    def __init__(self, is_production=False):
        self.tmp_dir = tempfile.TemporaryDirectory(prefix="academiccloud_test_")
        base = self.tmp_dir.name

        class _TestConfig:
            TESTING = True
            SECRET_KEY = "isolated-test-secret-key"
            SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
            SQLALCHEMY_TRACK_MODIFICATIONS = False
            SQLALCHEMY_ENGINE_OPTIONS = {
                "poolclass": StaticPool,
                "connect_args": {"check_same_thread": False}
            }
            IS_PRODUCTION = is_production
            USE_S3 = False
            S3_BUCKET_NAME = None
            ENABLE_CSRF = True
            MAX_CONTENT_LENGTH = 25 * 1024 * 1024
            SESSION_COOKIE_HTTPONLY = True
            SESSION_COOKIE_SAMESITE = "Lax"
            SESSION_COOKIE_SECURE = is_production
            PERMANENT_SESSION_LIFETIME = timedelta(hours=2)
            UPLOAD_ASSIGNMENTS_DIR = os.path.join(base, "assignments")
            UPLOAD_SUBMISSIONS_DIR = os.path.join(base, "submissions")
            UPLOAD_PROFILES_DIR = os.path.join(base, "profiles")

        for sub in ("assignments", "submissions", "profiles"):
            os.makedirs(os.path.join(base, sub), exist_ok=True)

        reset_rate_limiter()
        self.app = create_app(_TestConfig)
        with self.app.app_context():
            # Enforce FK constraints on SQLite just like MySQL
            @event.listens_for(db.engine, "connect")
            def _set_sqlite_pragma(dbapi_connection, connection_record):
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.close()

            db.create_all()
            self._seed_baseline_data()

    def _seed_baseline_data(self):
        # 1. Users (Admin + 2 Faculty + 3 Students)
        admin_u = User(name="System Administrator", email="admin@university.edu", role="Admin", is_active=True)
        admin_u.set_password("Password@123")

        fac1_u = User(name="Dr. Robert Smith", email="rsmith@university.edu", role="Faculty", is_active=True)
        fac1_u.set_password("Password@123")

        fac2_u = User(name="Prof. Sarah Jenkins", email="sjenkins@university.edu", role="Faculty", is_active=True)
        fac2_u.set_password("Password@123")

        stu1_u = User(name="Alice Johnson", email="alice.j@student.university.edu", role="Student", is_active=True)
        stu1_u.set_password("Password@123")

        stu2_u = User(name="Bob Williams", email="bob.w@student.university.edu", role="Student", is_active=True)
        stu2_u.set_password("Password@123")

        stu3_u = User(name="Charlie Davis", email="charlie.d@student.university.edu", role="Student", is_active=True)
        stu3_u.set_password("Password@123")

        db.session.add_all([admin_u, fac1_u, fac2_u, stu1_u, stu2_u, stu3_u])
        db.session.flush()

        # 2. Faculty & Student Profiles (IDs 1..2 and 1..3)
        fac1 = Faculty(user_id=fac1_u.user_id, department="Computer Science & Engineering")
        fac2 = Faculty(user_id=fac2_u.user_id, department="Information Technology")
        db.session.add_all([fac1, fac2])
        db.session.flush()

        stu1 = Student(user_id=stu1_u.user_id, roll_number="CS2026-001", section="A", course="B.Tech Computer Science", department="Computer Science & Engineering", year_of_study=3)
        stu2 = Student(user_id=stu2_u.user_id, roll_number="CS2026-002", section="A", course="B.Tech Computer Science", department="Computer Science & Engineering", year_of_study=3)
        stu3 = Student(user_id=stu3_u.user_id, roll_number="IT2026-003", section="B", course="B.Tech Information Technology", department="Information Technology", year_of_study=2)
        db.session.add_all([stu1, stu2, stu3])
        db.session.flush()

        # 3. Courses (1: CS401 -> fac1, 2: CS302 -> fac1, 3: IT305 -> fac2)
        c1 = Course(course_code="CS401", course_name="Cloud Computing Architecture", faculty_id=fac1.faculty_id)
        c2 = Course(course_code="CS302", course_name="Database Management Systems", faculty_id=fac1.faculty_id)
        c3 = Course(course_code="IT305", course_name="Distributed Systems & Security", faculty_id=fac2.faculty_id)
        db.session.add_all([c1, c2, c3])
        db.session.flush()

        # 4. Enrollments: Alice(1)->CS401,CS302; Bob(2)->CS401,CS302; Charlie(3)->IT305
        db.session.add_all([
            Enrollment(student_id=stu1.student_id, course_id=c1.course_id),
            Enrollment(student_id=stu1.student_id, course_id=c2.course_id),
            Enrollment(student_id=stu2.student_id, course_id=c1.course_id),
            Enrollment(student_id=stu2.student_id, course_id=c2.course_id),
            Enrollment(student_id=stu3.student_id, course_id=c3.course_id),
        ])

        # 5. Baseline Attendance Sessions
        s1 = AttendanceSession(course_id=c1.course_id, attendance_date=date(2026, 11, 1))
        s2 = AttendanceSession(course_id=c1.course_id, attendance_date=date(2026, 11, 2))
        s3 = AttendanceSession(course_id=c1.course_id, attendance_date=date(2026, 11, 3))
        db.session.add_all([s1, s2, s3])
        db.session.flush()

        db.session.add_all([
            AttendanceRecord(session_id=s1.session_id, student_id=stu1.student_id, attendance_status="Present"),
            AttendanceRecord(session_id=s2.session_id, student_id=stu1.student_id, attendance_status="Present"),
            AttendanceRecord(session_id=s3.session_id, student_id=stu1.student_id, attendance_status="Present"),
            AttendanceRecord(session_id=s1.session_id, student_id=stu2.student_id, attendance_status="Absent"),
            AttendanceRecord(session_id=s2.session_id, student_id=stu2.student_id, attendance_status="Absent"),
            AttendanceRecord(session_id=s3.session_id, student_id=stu2.student_id, attendance_status="Present"),
        ])

        # 6. Assessments
        a1 = Assessment(course_id=c1.course_id, assessment_name="Internal Test 1", maximum_marks=50.0)
        a2 = Assessment(course_id=c2.course_id, assessment_name="Midterm Evaluation", maximum_marks=50.0)
        a3 = Assessment(course_id=c3.course_id, assessment_name="Lab Assessment 1", maximum_marks=50.0)
        db.session.add_all([a1, a2, a3])
        db.session.flush()

        db.session.add_all([
            Mark(assessment_id=a1.assessment_id, student_id=stu1.student_id, obtained_marks=44.0),
            Mark(assessment_id=a2.assessment_id, student_id=stu1.student_id, obtained_marks=41.0),
        ])

        # 7. Assignments & Submissions (assignments 1..3, submissions 1..2)
        asg1 = Assignment(
            course_id=c1.course_id,
            title="AWS Architecture Blueprint",
            description="Design highly available VPC architecture.",
            deadline=datetime.now() + timedelta(days=7),
            file_location="aws_blueprint_brief.txt",
        )
        asg2 = Assignment(
            course_id=c2.course_id,
            title="Normalization & Indexing",
            description="Normalize schema to 3NF.",
            deadline=datetime.now() + timedelta(days=5),
            file_location="dbms_brief.txt",
        )
        asg3 = Assignment(
            course_id=c3.course_id,
            title="Consensus Protocols",
            description="Implement Raft leader election.",
            deadline=datetime.now() + timedelta(days=5),
            file_location="it305_brief.txt",
        )
        db.session.add_all([asg1, asg2, asg3])
        db.session.flush()

        sub1 = Submission(
            assignment_id=asg1.assignment_id,
            student_id=stu1.student_id,
            submission_file="alice_baseline.txt",
            status="Submitted",
        )
        sub2 = Submission(
            assignment_id=asg1.assignment_id,
            student_id=stu2.student_id,
            submission_file="bob_baseline.txt",
            status="Submitted",
        )
        db.session.add_all([sub1, sub2])
        db.session.commit()

    def cleanup(self):
        self.tmp_dir.cleanup()


def get_csrf(client):
    res = client.get('/api/auth/csrf')
    return json.loads(res.data)['csrf_token']


def login_as(client, email, password="Password@123"):
    csrf = get_csrf(client)
    res = client.post(
        '/login',
        data=json.dumps({"email": email, "password": password}),
        content_type='application/json',
        headers={'X-CSRF-Token': csrf}
    )
    return res, json.loads(res.data)
