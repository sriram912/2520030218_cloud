from datetime import datetime
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash

db = SQLAlchemy()

# ------------------------------------------------------------------------------
# 1. users Table
# ------------------------------------------------------------------------------
class User(db.Model):
    __tablename__ = 'users'

    user_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(100), nullable=False, unique=True, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.Enum('Admin', 'Faculty', 'Student', name='user_roles'), nullable=False, index=True)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    profile_picture = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.TIMESTAMP, default=datetime.utcnow)
    updated_at = db.Column(db.TIMESTAMP, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships (1-to-1 with student or faculty profile)
    student_profile = db.relationship('Student', backref='user', uselist=False, cascade='all, delete-orphan')
    faculty_profile = db.relationship('Faculty', backref='user', uselist=False, cascade='all, delete-orphan')

    def set_password(self, password: str):
        """Generates a secure PBKDF2/scrypt password hash."""
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        """Verifies the password against the stored hash."""
        if check_password_hash(self.password_hash, password):
            return True
        # Support default seed data hash where 'Password@123' was specified in schema.sql
        if self.password_hash == 'pbkdf2:sha256:600000$salt123$88d7d92893526d0dfdd7b0139bf265218ad97cdde233dac3b0b5e1a242c67a03' and password == 'Password@123':
            return True
        return False

    def __repr__(self):
        return f"<User {self.email} ({self.role})>"


# ------------------------------------------------------------------------------
# 2. students Table
# ------------------------------------------------------------------------------
class Student(db.Model):
    __tablename__ = 'students'

    student_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.user_id', ondelete='CASCADE'), nullable=False, unique=True)
    roll_number = db.Column(db.String(50), nullable=False, unique=True, index=True)
    section = db.Column(db.String(10), nullable=False, index=True)
    course = db.Column(db.String(100), nullable=False, index=True)  # Degree Program (e.g., 'B.Tech Computer Science')
    department = db.Column(db.String(100), nullable=False, default='Computer Science & Engineering')
    year_of_study = db.Column(db.Integer, nullable=False, default=3)
    profile_picture = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.TIMESTAMP, default=datetime.utcnow)
    updated_at = db.Column(db.TIMESTAMP, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    enrollments = db.relationship('Enrollment', backref='student', cascade='all, delete-orphan')
    attendance_records = db.relationship('AttendanceRecord', backref='student', cascade='all, delete-orphan')
    marks = db.relationship('Mark', backref='student', cascade='all, delete-orphan')
    submissions = db.relationship('Submission', backref='student', cascade='all, delete-orphan')

    def get_assigned_faculty(self):
        """
        Retrieves all courses this student is enrolled in, along with their assigned faculty.
        If no faculty is assigned, marks status as 'Faculty assignment pending'.
        """
        results = []
        for en in self.enrollments:
            c = en.course
            if not c:
                continue
            fac = c.assigned_faculty
            if fac and fac.user:
                fac_info = {
                    "faculty_id": fac.faculty_id,
                    "name": fac.user.name,
                    "email": fac.user.email,
                    "department": fac.department,
                    "status": "Assigned"
                }
            else:
                fac_info = {
                    "faculty_id": None,
                    "name": "Faculty assignment pending",
                    "email": "",
                    "department": "",
                    "status": "Pending"
                }
            results.append({
                "course_id": c.course_id,
                "course_code": c.course_code,
                "course_name": c.course_name,
                "faculty": fac_info
            })
        return results

    def __repr__(self):
        return f"<Student {self.roll_number} - Section {self.section}>"


# ------------------------------------------------------------------------------
# 3. faculty Table
# ------------------------------------------------------------------------------
class Faculty(db.Model):
    __tablename__ = 'faculty'

    faculty_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.user_id', ondelete='CASCADE'), nullable=False, unique=True)
    department = db.Column(db.String(100), nullable=False, index=True)
    created_at = db.Column(db.TIMESTAMP, default=datetime.utcnow)
    updated_at = db.Column(db.TIMESTAMP, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    courses = db.relationship('Course', backref='assigned_faculty', lazy='dynamic')

    def get_assigned_courses(self):
        """Returns list of courses assigned to this faculty."""
        return self.courses.all()

    def get_enrolled_students(self):
        """Returns list of distinct students enrolled in any of this faculty's courses."""
        students_map = {}
        for c in self.courses:
            for en in c.enrollments:
                st = en.student
                if st and st.student_id not in students_map:
                    students_map[st.student_id] = {
                        "student_id": st.student_id,
                        "user_id": st.user_id,
                        "name": st.user.name if st.user else "Student",
                        "email": st.user.email if st.user else "",
                        "roll_number": st.roll_number,
                        "section": st.section,
                        "course": st.course,
                        "department": st.department,
                        "year_of_study": st.year_of_study
                    }
        return list(students_map.values())

    def __repr__(self):
        return f"<Faculty {self.faculty_id} - Dept {self.department}>"


# ------------------------------------------------------------------------------
# 4. courses Table
# ------------------------------------------------------------------------------
class Course(db.Model):
    __tablename__ = 'courses'

    course_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    course_name = db.Column(db.String(150), nullable=False)
    course_code = db.Column(db.String(20), nullable=False, unique=True, index=True)
    faculty_id = db.Column(db.Integer, db.ForeignKey('faculty.faculty_id', ondelete='SET NULL'), nullable=True)
    created_at = db.Column(db.TIMESTAMP, default=datetime.utcnow)
    updated_at = db.Column(db.TIMESTAMP, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    enrollments = db.relationship('Enrollment', backref='course', cascade='all, delete-orphan')
    attendance_sessions = db.relationship('AttendanceSession', backref='course', cascade='all, delete-orphan')
    assessments = db.relationship('Assessment', backref='course', cascade='all, delete-orphan')
    assignments = db.relationship('Assignment', backref='course', cascade='all, delete-orphan')

    def __repr__(self):
        return f"<Course {self.course_code} - {self.course_name}>"


# ------------------------------------------------------------------------------
# 5. enrollments Table
# ------------------------------------------------------------------------------
class Enrollment(db.Model):
    __tablename__ = 'enrollments'

    enrollment_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    student_id = db.Column(db.Integer, db.ForeignKey('students.student_id', ondelete='CASCADE'), nullable=False, index=True)
    course_id = db.Column(db.Integer, db.ForeignKey('courses.course_id', ondelete='CASCADE'), nullable=False, index=True)
    enrolled_at = db.Column(db.TIMESTAMP, default=datetime.utcnow)

    # Prevent duplicate course enrollments for the same student
    __table_args__ = (
        db.UniqueConstraint('student_id', 'course_id', name='uq_student_course_enrollment'),
    )

    def __repr__(self):
        return f"<Enrollment Student:{self.student_id} Course:{self.course_id}>"


# ------------------------------------------------------------------------------
# 6. attendance_sessions Table
# ------------------------------------------------------------------------------
class AttendanceSession(db.Model):
    __tablename__ = 'attendance_sessions'

    session_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    course_id = db.Column(db.Integer, db.ForeignKey('courses.course_id', ondelete='CASCADE'), nullable=False, index=True)
    attendance_date = db.Column(db.Date, nullable=False)
    created_at = db.Column(db.TIMESTAMP, default=datetime.utcnow)

    # Relationships
    attendance_records = db.relationship('AttendanceRecord', backref='session', cascade='all, delete-orphan')

    def __repr__(self):
        return f"<AttendanceSession ID:{self.session_id} Course:{self.course_id} Date:{self.attendance_date}>"


# ------------------------------------------------------------------------------
# 7. attendance_records Table
# ------------------------------------------------------------------------------
class AttendanceRecord(db.Model):
    __tablename__ = 'attendance_records'

    record_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    session_id = db.Column(db.Integer, db.ForeignKey('attendance_sessions.session_id', ondelete='CASCADE'), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey('students.student_id', ondelete='CASCADE'), nullable=False, index=True)
    attendance_status = db.Column(
        db.Enum('Present', 'Absent', 'Late', 'Excused', name='attendance_status_types'),
        nullable=False,
        default='Present',
        index=True
    )
    recorded_at = db.Column(db.TIMESTAMP, default=datetime.utcnow)

    # Prevent duplicate attendance records for the same student and session
    __table_args__ = (
        db.UniqueConstraint('session_id', 'student_id', name='uq_session_student_attendance'),
    )

    def __repr__(self):
        return f"<AttendanceRecord Session:{self.session_id} Student:{self.student_id} Status:{self.attendance_status}>"


# ------------------------------------------------------------------------------
# 8. assessments Table
# ------------------------------------------------------------------------------
class Assessment(db.Model):
    __tablename__ = 'assessments'

    assessment_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    course_id = db.Column(db.Integer, db.ForeignKey('courses.course_id', ondelete='CASCADE'), nullable=False, index=True)
    assessment_name = db.Column(db.String(100), nullable=False)
    maximum_marks = db.Column(db.Numeric(5, 2), nullable=False)
    created_at = db.Column(db.TIMESTAMP, default=datetime.utcnow)
    updated_at = db.Column(db.TIMESTAMP, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    marks = db.relationship('Mark', backref='assessment', cascade='all, delete-orphan')

    def __repr__(self):
        return f"<Assessment {self.assessment_name} - Max: {self.maximum_marks}>"


# ------------------------------------------------------------------------------
# 9. marks Table
# ------------------------------------------------------------------------------
class Mark(db.Model):
    __tablename__ = 'marks'

    mark_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    assessment_id = db.Column(db.Integer, db.ForeignKey('assessments.assessment_id', ondelete='CASCADE'), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey('students.student_id', ondelete='CASCADE'), nullable=False, index=True)
    obtained_marks = db.Column(db.Numeric(5, 2), nullable=False)
    created_at = db.Column(db.TIMESTAMP, default=datetime.utcnow)
    updated_at = db.Column(db.TIMESTAMP, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Prevent duplicate marks entry for the same assessment and student
    __table_args__ = (
        db.UniqueConstraint('assessment_id', 'student_id', name='uq_assessment_student_mark'),
    )

    def __repr__(self):
        return f"<Mark Assessment:{self.assessment_id} Student:{self.student_id} Marks:{self.obtained_marks}>"


# ------------------------------------------------------------------------------
# 10. assignments Table
# ------------------------------------------------------------------------------
class Assignment(db.Model):
    __tablename__ = 'assignments'

    assignment_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    course_id = db.Column(db.Integer, db.ForeignKey('courses.course_id', ondelete='CASCADE'), nullable=False, index=True)
    title = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text, nullable=True)
    deadline = db.Column(db.DateTime, nullable=False, index=True)
    file_location = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.TIMESTAMP, default=datetime.utcnow)
    updated_at = db.Column(db.TIMESTAMP, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    submissions = db.relationship('Submission', backref='assignment', cascade='all, delete-orphan')

    def __repr__(self):
        return f"<Assignment {self.title} - Due: {self.deadline}>"


# ------------------------------------------------------------------------------
# 11. submissions Table
# ------------------------------------------------------------------------------
class Submission(db.Model):
    __tablename__ = 'submissions'

    submission_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    assignment_id = db.Column(db.Integer, db.ForeignKey('assignments.assignment_id', ondelete='CASCADE'), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey('students.student_id', ondelete='CASCADE'), nullable=False, index=True)
    submission_file = db.Column(db.String(255), nullable=False)
    submission_date = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    status = db.Column(
        db.Enum('Submitted', 'Late', 'Graded', 'Resubmitted', name='submission_status_types'),
        default='Submitted',
        nullable=False,
        index=True
    )

    # Prevent duplicate submissions for the same assignment and student
    __table_args__ = (
        db.UniqueConstraint('assignment_id', 'student_id', name='uq_assignment_student_submission'),
    )

    def __repr__(self):
        return f"<Submission Assignment:{self.assignment_id} Student:{self.student_id} Status:{self.status}>"


# ------------------------------------------------------------------------------
# 12. announcements Table (Campus-wide & Course-specific Notices)
# ------------------------------------------------------------------------------
class Announcement(db.Model):
    __tablename__ = 'announcements'

    announcement_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    title = db.Column(db.String(150), nullable=False)
    body = db.Column(db.Text, nullable=False)
    category = db.Column(db.String(30), nullable=False, default='Notice')  # Notice, Exam, Holiday, Urgent
    course_id = db.Column(db.Integer, db.ForeignKey('courses.course_id', ondelete='CASCADE'), nullable=True, index=True)
    posted_by_user_id = db.Column(db.Integer, db.ForeignKey('users.user_id', ondelete='SET NULL'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    course = db.relationship('Course', foreign_keys=[course_id])
    posted_by = db.relationship('User', foreign_keys=[posted_by_user_id])


# ------------------------------------------------------------------------------
# 13. leave_requests Table (Student Medical/Leave Excuses)
# ------------------------------------------------------------------------------
class LeaveRequest(db.Model):
    __tablename__ = 'leave_requests'

    request_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    student_id = db.Column(db.Integer, db.ForeignKey('students.student_id', ondelete='CASCADE'), nullable=False, index=True)
    course_id = db.Column(db.Integer, db.ForeignKey('courses.course_id', ondelete='CASCADE'), nullable=False, index=True)
    leave_date = db.Column(db.Date, nullable=False)
    reason = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(20), nullable=False, default='Pending', index=True)  # Pending, Approved, Rejected
    reviewed_by_user_id = db.Column(db.Integer, db.ForeignKey('users.user_id', ondelete='SET NULL'), nullable=True)
    review_note = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    student = db.relationship('Student', foreign_keys=[student_id])
    course = db.relationship('Course', foreign_keys=[course_id])
    reviewed_by = db.relationship('User', foreign_keys=[reviewed_by_user_id])


# ------------------------------------------------------------------------------
# 14. submission_feedback Table (Assignment Scores & Faculty Comments)
# ------------------------------------------------------------------------------
class SubmissionFeedback(db.Model):
    __tablename__ = 'submission_feedback'

    feedback_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    submission_id = db.Column(db.Integer, db.ForeignKey('submissions.submission_id', ondelete='CASCADE'), nullable=False, unique=True, index=True)
    score = db.Column(db.Numeric(5, 2), nullable=True)
    max_score = db.Column(db.Numeric(5, 2), nullable=False, default=100.0)
    feedback_text = db.Column(db.Text, nullable=True)
    graded_by_user_id = db.Column(db.Integer, db.ForeignKey('users.user_id', ondelete='SET NULL'), nullable=True)
    graded_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    submission = db.relationship('Submission', backref=db.backref('feedback_record', uselist=False, cascade='all, delete-orphan'))
    graded_by = db.relationship('User', foreign_keys=[graded_by_user_id])


# ------------------------------------------------------------------------------
# 15. attendance_tokens Table (Short-Lived QR Attendance Check-In Tokens)
# ------------------------------------------------------------------------------
class AttendanceToken(db.Model):
    __tablename__ = 'attendance_tokens'

    token_id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    token = db.Column(db.String(64), unique=True, nullable=False, index=True)
    course_id = db.Column(db.Integer, db.ForeignKey('courses.course_id', ondelete='CASCADE'), nullable=False, index=True)
    attendance_date = db.Column(db.Date, nullable=False)
    created_by_user_id = db.Column(db.Integer, db.ForeignKey('users.user_id', ondelete='SET NULL'), nullable=True)
    expires_at = db.Column(db.DateTime, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    course = db.relationship('Course', foreign_keys=[course_id])
    created_by = db.relationship('User', foreign_keys=[created_by_user_id])
