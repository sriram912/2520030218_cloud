# Database ER Diagram & Relational Schema Documentation

Vector Diagram: [database_er_diagram.svg](file:///c:/Users/sriram/OneDrive/Desktop/cloud/documentation/final-report/database_er_diagram/database_er_diagram.svg)

This document provides the complete schema specification and Entity-Relationship diagram for the 11 relational database tables in **MySQL 8.0** (`student_academic_management`).

---

## 1. Entity-Relationship (ER) Diagram

```mermaid
erDiagram
    users ||--o| students : "1:1 has profile"
    users ||--o| faculty : "1:1 has profile"
    faculty ||--o{ courses : "1:N teaches"
    students ||--o{ enrollments : "1:N enrolls"
    courses ||--o{ enrollments : "1:N includes"
    courses ||--o{ attendance_sessions : "1:N schedules"
    attendance_sessions ||--o{ attendance_records : "1:N records"
    students ||--o{ attendance_records : "1:N attends"
    courses ||--o{ assessments : "1:N contains"
    assessments ||--o{ marks : "1:N evaluates"
    students ||--o{ marks : "1:N receives"
    courses ||--o{ assignments : "1:N issues"
    assignments ||--o{ submissions : "1:N receives"
    students ||--o{ submissions : "1:N submits"

    users {
        int user_id PK "AUTO_INCREMENT"
        varchar name "NOT NULL"
        varchar email UK "NOT NULL, UNIQUE"
        varchar password_hash "PBKDF2-SHA256"
        enum role "Admin, Faculty, Student"
        timestamp created_at
        timestamp updated_at
    }

    students {
        int student_id PK "AUTO_INCREMENT"
        int user_id FK "NOT NULL, UNIQUE -> users.user_id (CASCADE)"
        varchar roll_number UK "NOT NULL, UNIQUE"
        varchar section "NOT NULL"
        varchar course "NOT NULL"
        timestamp created_at
        timestamp updated_at
    }

    faculty {
        int faculty_id PK "AUTO_INCREMENT"
        int user_id FK "NOT NULL, UNIQUE -> users.user_id (CASCADE)"
        varchar department "NOT NULL"
        timestamp created_at
        timestamp updated_at
    }

    courses {
        int course_id PK "AUTO_INCREMENT"
        varchar course_name "NOT NULL"
        varchar course_code UK "NOT NULL, UNIQUE"
        int faculty_id FK "NULL -> faculty.faculty_id (SET NULL)"
        timestamp created_at
        timestamp updated_at
    }

    enrollments {
        int enrollment_id PK "AUTO_INCREMENT"
        int student_id FK "NOT NULL -> students.student_id (CASCADE)"
        int course_id FK "NOT NULL -> courses.course_id (CASCADE)"
        timestamp enrolled_at
    }

    attendance_sessions {
        int session_id PK "AUTO_INCREMENT"
        int course_id FK "NOT NULL -> courses.course_id (CASCADE)"
        date attendance_date "NOT NULL"
        timestamp created_at
    }

    attendance_records {
        int record_id PK "AUTO_INCREMENT"
        int session_id FK "NOT NULL -> attendance_sessions.session_id (CASCADE)"
        int student_id FK "NOT NULL -> students.student_id (CASCADE)"
        enum attendance_status "Present, Absent, Late, Excused"
        timestamp recorded_at
    }

    assessments {
        int assessment_id PK "AUTO_INCREMENT"
        int course_id FK "NOT NULL -> courses.course_id (CASCADE)"
        varchar assessment_name "NOT NULL"
        decimal maximum_marks "CHECK > 0"
        timestamp created_at
        timestamp updated_at
    }

    marks {
        int mark_id PK "AUTO_INCREMENT"
        int assessment_id FK "NOT NULL -> assessments.assessment_id (CASCADE)"
        int student_id FK "NOT NULL -> students.student_id (CASCADE)"
        decimal obtained_marks "CHECK >= 0"
        timestamp created_at
        timestamp updated_at
    }

    assignments {
        int assignment_id PK "AUTO_INCREMENT"
        int course_id FK "NOT NULL -> courses.course_id (CASCADE)"
        varchar title "NOT NULL"
        text description
        datetime deadline "NOT NULL"
        varchar file_location "S3 object key"
        timestamp created_at
        timestamp updated_at
    }

    submissions {
        int submission_id PK "AUTO_INCREMENT"
        int assignment_id FK "NOT NULL -> assignments.assignment_id (CASCADE)"
        int student_id FK "NOT NULL -> students.student_id (CASCADE)"
        varchar submission_file "S3 object key"
        datetime submission_date "NOT NULL"
        enum status "Submitted, Late, Graded, Resubmitted"
    }
```

---

## 2. Table Specifications & Constraints

### 1. `users`
- **Primary Key**: `user_id` (INT, AUTO_INCREMENT)
- **Unique Constraints**: `email` (VARCHAR(100))
- **Indexes**: `idx_users_role`, `idx_users_email`
- **Business Rule**: Enforces secure PBKDF2-SHA256 password hashes; isolates Admin, Faculty, and Student authentication.

### 2. `students`
- **Primary Key**: `student_id` (INT, AUTO_INCREMENT)
- **Foreign Keys**: `user_id` &rarr; `users(user_id)` ON DELETE CASCADE
- **Unique Constraints**: `user_id`, `roll_number`
- **Indexes**: `idx_students_roll_number`, `idx_students_section`, `idx_students_course`

### 3. `faculty`
- **Primary Key**: `faculty_id` (INT, AUTO_INCREMENT)
- **Foreign Keys**: `user_id` &rarr; `users(user_id)` ON DELETE CASCADE
- **Unique Constraints**: `user_id`
- **Indexes**: `idx_faculty_department`

### 4. `courses`
- **Primary Key**: `course_id` (INT, AUTO_INCREMENT)
- **Foreign Keys**: `faculty_id` &rarr; `faculty(faculty_id)` ON DELETE SET NULL
- **Unique Constraints**: `course_code`
- **Indexes**: `idx_courses_faculty`, `idx_courses_code`

### 5. `enrollments`
- **Primary Key**: `enrollment_id` (INT, AUTO_INCREMENT)
- **Foreign Keys**: `student_id` &rarr; `students(student_id)` ON DELETE CASCADE, `course_id` &rarr; `courses(course_id)` ON DELETE CASCADE
- **Unique Constraints**: Composite `uq_student_course_enrollment` on `(student_id, course_id)`

### 6. `attendance_sessions`
- **Primary Key**: `session_id` (INT, AUTO_INCREMENT)
- **Foreign Keys**: `course_id` &rarr; `courses(course_id)` ON DELETE CASCADE
- **Indexes**: `idx_sessions_course_date` on `(course_id, attendance_date)`

### 7. `attendance_records`
- **Primary Key**: `record_id` (INT, AUTO_INCREMENT)
- **Foreign Keys**: `session_id` &rarr; `attendance_sessions(session_id)` ON DELETE CASCADE, `student_id` &rarr; `students(student_id)` ON DELETE CASCADE
- **Unique Constraints**: Composite `uq_session_student_attendance` on `(session_id, student_id)`
- **Business Rule**: Prevents duplicate daily attendance submissions for the same student and lecture session.

### 8. `assessments`
- **Primary Key**: `assessment_id` (INT, AUTO_INCREMENT)
- **Foreign Keys**: `course_id` &rarr; `courses(course_id)` ON DELETE CASCADE
- **Check Constraints**: `chk_assessment_max_marks` (`maximum_marks > 0`)

### 9. `marks`
- **Primary Key**: `mark_id` (INT, AUTO_INCREMENT)
- **Foreign Keys**: `assessment_id` &rarr; `assessments(assessment_id)` ON DELETE CASCADE, `student_id` &rarr; `students(student_id)` ON DELETE CASCADE
- **Unique Constraints**: Composite `uq_assessment_student_mark` on `(assessment_id, student_id)`
- **Check Constraints**: `chk_marks_non_negative` (`obtained_marks >= 0`)

### 10. `assignments`
- **Primary Key**: `assignment_id` (INT, AUTO_INCREMENT)
- **Foreign Keys**: `course_id` &rarr; `courses(course_id)` ON DELETE CASCADE
- **Attributes**: `file_location` stores S3 object key `assignments/<filename>`

### 11. `submissions`
- **Primary Key**: `submission_id` (INT, AUTO_INCREMENT)
- **Foreign Keys**: `assignment_id` &rarr; `assignments(assignment_id)` ON DELETE CASCADE, `student_id` &rarr; `students(student_id)` ON DELETE CASCADE
- **Unique Constraints**: Composite `uq_assignment_student_submission` on `(assignment_id, student_id)`
- **Attributes**: `submission_file` stores S3 object key `submissions/<filename>`, `status` ENUM ('Submitted', 'Late', 'Graded', 'Resubmitted')
