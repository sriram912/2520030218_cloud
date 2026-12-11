-- ==============================================================================
-- Cloud-Based Student Academic Management System
-- Database Schema for MySQL 8.0
-- Database Name: student_academic_management
-- ==============================================================================

-- Create database if it does not already exist
CREATE DATABASE IF NOT EXISTS `student_academic_management`
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

USE `student_academic_management`;

-- Disable foreign key checks during schema initialization/reload
SET FOREIGN_KEY_CHECKS = 0;

-- ------------------------------------------------------------------------------
-- Table 1: users
-- Core authentication and role management (Admin, Faculty, Student)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `users` (
    `user_id` INT AUTO_INCREMENT PRIMARY KEY,
    `name` VARCHAR(100) NOT NULL,
    `email` VARCHAR(100) NOT NULL UNIQUE,
    `password_hash` VARCHAR(255) NOT NULL,
    `role` ENUM('Admin', 'Faculty', 'Student') NOT NULL,
    `created_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    `updated_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX `idx_users_role` (`role`),
    INDEX `idx_users_email` (`email`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ------------------------------------------------------------------------------
-- Table 2: students
-- Profile details for student users (1-to-1 relationship with users table)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `students` (
    `student_id` INT AUTO_INCREMENT PRIMARY KEY,
    `user_id` INT NOT NULL UNIQUE,
    `roll_number` VARCHAR(50) NOT NULL UNIQUE,
    `section` VARCHAR(10) NOT NULL,
    `course` VARCHAR(100) NOT NULL,
    `created_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    `updated_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT `fk_students_user`
        FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`)
        ON DELETE CASCADE ON UPDATE CASCADE,
    INDEX `idx_students_roll_number` (`roll_number`),
    INDEX `idx_students_section` (`section`),
    INDEX `idx_students_course` (`course`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ------------------------------------------------------------------------------
-- Table 3: faculty
-- Profile details for faculty users (1-to-1 relationship with users table)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `faculty` (
    `faculty_id` INT AUTO_INCREMENT PRIMARY KEY,
    `user_id` INT NOT NULL UNIQUE,
    `department` VARCHAR(100) NOT NULL,
    `created_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    `updated_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT `fk_faculty_user`
        FOREIGN KEY (`user_id`) REFERENCES `users` (`user_id`)
        ON DELETE CASCADE ON UPDATE CASCADE,
    INDEX `idx_faculty_department` (`department`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ------------------------------------------------------------------------------
-- Table 4: courses
-- Courses offered, assigned to faculty members
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `courses` (
    `course_id` INT AUTO_INCREMENT PRIMARY KEY,
    `course_name` VARCHAR(150) NOT NULL,
    `course_code` VARCHAR(20) NOT NULL UNIQUE,
    `faculty_id` INT NULL,
    `created_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    `updated_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT `fk_courses_faculty`
        FOREIGN KEY (`faculty_id`) REFERENCES `faculty` (`faculty_id`)
        ON DELETE SET NULL ON UPDATE CASCADE,
    INDEX `idx_courses_faculty` (`faculty_id`),
    INDEX `idx_courses_code` (`course_code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ------------------------------------------------------------------------------
-- Table 5: enrollments
-- Maps students to enrolled courses (Many-to-Many mapping)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `enrollments` (
    `enrollment_id` INT AUTO_INCREMENT PRIMARY KEY,
    `student_id` INT NOT NULL,
    `course_id` INT NOT NULL,
    `enrolled_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT `uq_student_course_enrollment` UNIQUE (`student_id`, `course_id`),
    CONSTRAINT `fk_enrollments_student`
        FOREIGN KEY (`student_id`) REFERENCES `students` (`student_id`)
        ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT `fk_enrollments_course`
        FOREIGN KEY (`course_id`) REFERENCES `courses` (`course_id`)
        ON DELETE CASCADE ON UPDATE CASCADE,
    INDEX `idx_enrollments_student` (`student_id`),
    INDEX `idx_enrollments_course` (`course_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ------------------------------------------------------------------------------
-- Table 6: attendance_sessions
-- Represents a specific class/lecture session scheduled for attendance
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `attendance_sessions` (
    `session_id` INT AUTO_INCREMENT PRIMARY KEY,
    `course_id` INT NOT NULL,
    `attendance_date` DATE NOT NULL,
    `created_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT `fk_sessions_course`
        FOREIGN KEY (`course_id`) REFERENCES `courses` (`course_id`)
        ON DELETE CASCADE ON UPDATE CASCADE,
    INDEX `idx_sessions_course_date` (`course_id`, `attendance_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ------------------------------------------------------------------------------
-- Table 7: attendance_records
-- Student attendance status per session. Prevents duplicate records per session.
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `attendance_records` (
    `record_id` INT AUTO_INCREMENT PRIMARY KEY,
    `session_id` INT NOT NULL,
    `student_id` INT NOT NULL,
    `attendance_status` ENUM('Present', 'Absent', 'Late', 'Excused') NOT NULL DEFAULT 'Present',
    `recorded_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT `uq_session_student_attendance` UNIQUE (`session_id`, `student_id`),
    CONSTRAINT `fk_attendance_session`
        FOREIGN KEY (`session_id`) REFERENCES `attendance_sessions` (`session_id`)
        ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT `fk_attendance_student`
        FOREIGN KEY (`student_id`) REFERENCES `students` (`student_id`)
        ON DELETE CASCADE ON UPDATE CASCADE,
    INDEX `idx_attendance_session` (`session_id`),
    INDEX `idx_attendance_student` (`student_id`),
    INDEX `idx_attendance_status` (`attendance_status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ------------------------------------------------------------------------------
-- Table 8: assessments
-- Tests, quizzes, and exams conducted for a course
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `assessments` (
    `assessment_id` INT AUTO_INCREMENT PRIMARY KEY,
    `course_id` INT NOT NULL,
    `assessment_name` VARCHAR(100) NOT NULL,
    `maximum_marks` DECIMAL(5, 2) NOT NULL,
    `created_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    `updated_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT `chk_assessment_max_marks` CHECK (`maximum_marks` > 0),
    CONSTRAINT `fk_assessments_course`
        FOREIGN KEY (`course_id`) REFERENCES `courses` (`course_id`)
        ON DELETE CASCADE ON UPDATE CASCADE,
    INDEX `idx_assessments_course` (`course_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ------------------------------------------------------------------------------
-- Table 9: marks
-- Grades scored by students in assessments. Prevents duplicate mark entries.
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `marks` (
    `mark_id` INT AUTO_INCREMENT PRIMARY KEY,
    `assessment_id` INT NOT NULL,
    `student_id` INT NOT NULL,
    `obtained_marks` DECIMAL(5, 2) NOT NULL,
    `created_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    `updated_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT `uq_assessment_student_mark` UNIQUE (`assessment_id`, `student_id`),
    CONSTRAINT `chk_marks_non_negative` CHECK (`obtained_marks` >= 0),
    CONSTRAINT `fk_marks_assessment`
        FOREIGN KEY (`assessment_id`) REFERENCES `assessments` (`assessment_id`)
        ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT `fk_marks_student`
        FOREIGN KEY (`student_id`) REFERENCES `students` (`student_id`)
        ON DELETE CASCADE ON UPDATE CASCADE,
    INDEX `idx_marks_assessment` (`assessment_id`),
    INDEX `idx_marks_student` (`student_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ------------------------------------------------------------------------------
-- Table 10: assignments
-- Homework or projects given to students in a course
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `assignments` (
    `assignment_id` INT AUTO_INCREMENT PRIMARY KEY,
    `course_id` INT NOT NULL,
    `title` VARCHAR(150) NOT NULL,
    `description` TEXT NULL,
    `deadline` DATETIME NOT NULL,
    `file_location` VARCHAR(255) NULL,
    `created_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    `updated_at` TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    CONSTRAINT `fk_assignments_course`
        FOREIGN KEY (`course_id`) REFERENCES `courses` (`course_id`)
        ON DELETE CASCADE ON UPDATE CASCADE,
    INDEX `idx_assignments_course` (`course_id`),
    INDEX `idx_assignments_deadline` (`deadline`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ------------------------------------------------------------------------------
-- Table 11: submissions
-- Assignment submissions by students. Prevents duplicate submissions per student.
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `submissions` (
    `submission_id` INT AUTO_INCREMENT PRIMARY KEY,
    `assignment_id` INT NOT NULL,
    `student_id` INT NOT NULL,
    `submission_file` VARCHAR(255) NOT NULL,
    `submission_date` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    `status` ENUM('Submitted', 'Late', 'Graded', 'Resubmitted') NOT NULL DEFAULT 'Submitted',
    CONSTRAINT `uq_assignment_student_submission` UNIQUE (`assignment_id`, `student_id`),
    CONSTRAINT `fk_submissions_assignment`
        FOREIGN KEY (`assignment_id`) REFERENCES `assignments` (`assignment_id`)
        ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT `fk_submissions_student`
        FOREIGN KEY (`student_id`) REFERENCES `students` (`student_id`)
        ON DELETE CASCADE ON UPDATE CASCADE,
    INDEX `idx_submissions_assignment` (`assignment_id`),
    INDEX `idx_submissions_student` (`student_id`),
    INDEX `idx_submissions_status` (`status`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Re-enable foreign key checks
SET FOREIGN_KEY_CHECKS = 1;

-- ==============================================================================
-- SAMPLE DATA FOR TESTING
-- Default test account password: Password@123
-- Stored as standard PBKDF2-SHA256 password hash compatible with Werkzeug
-- ==============================================================================

-- 1. Insert Sample Users (Admin, Faculty, Students)
-- Hash for 'Password@123': pbkdf2:sha256:600000$salt123$88d7d92893526d0dfdd7b0139bf265218ad97cdde233dac3b0b5e1a242c67a03
INSERT INTO `users` (`user_id`, `name`, `email`, `password_hash`, `role`) VALUES
(1, 'System Administrator', 'admin@university.edu', 'pbkdf2:sha256:600000$salt123$88d7d92893526d0dfdd7b0139bf265218ad97cdde233dac3b0b5e1a242c67a03', 'Admin'),
(2, 'Dr. Robert Smith', 'rsmith@university.edu', 'pbkdf2:sha256:600000$salt123$88d7d92893526d0dfdd7b0139bf265218ad97cdde233dac3b0b5e1a242c67a03', 'Faculty'),
(3, 'Prof. Sarah Jenkins', 'sjenkins@university.edu', 'pbkdf2:sha256:600000$salt123$88d7d92893526d0dfdd7b0139bf265218ad97cdde233dac3b0b5e1a242c67a03', 'Faculty'),
(4, 'Alice Johnson', 'alice.j@student.university.edu', 'pbkdf2:sha256:600000$salt123$88d7d92893526d0dfdd7b0139bf265218ad97cdde233dac3b0b5e1a242c67a03', 'Student'),
(5, 'Bob Williams', 'bob.w@student.university.edu', 'pbkdf2:sha256:600000$salt123$88d7d92893526d0dfdd7b0139bf265218ad97cdde233dac3b0b5e1a242c67a03', 'Student'),
(6, 'Charlie Brown', 'charlie.b@student.university.edu', 'pbkdf2:sha256:600000$salt123$88d7d92893526d0dfdd7b0139bf265218ad97cdde233dac3b0b5e1a242c67a03', 'Student')
ON DUPLICATE KEY UPDATE `name`=VALUES(`name`);

-- 2. Insert Sample Faculty
INSERT INTO `faculty` (`faculty_id`, `user_id`, `department`) VALUES
(1, 2, 'Computer Science & Engineering'),
(2, 3, 'Information Technology')
ON DUPLICATE KEY UPDATE `department`=VALUES(`department`);

-- 3. Insert Sample Students
INSERT INTO `students` (`student_id`, `user_id`, `roll_number`, `section`, `course`) VALUES
(1, 4, 'CS2026-001', 'A', 'B.Tech Computer Science'),
(2, 5, 'CS2026-002', 'A', 'B.Tech Computer Science'),
(3, 6, 'IT2026-001', 'B', 'B.Tech Information Technology')
ON DUPLICATE KEY UPDATE `roll_number`=VALUES(`roll_number`);

-- 4. Insert Sample Courses
INSERT INTO `courses` (`course_id`, `course_name`, `course_code`, `faculty_id`) VALUES
(1, 'Cloud Computing Architecture', 'CS401', 1),
(2, 'Database Management Systems', 'CS302', 1),
(3, 'Web Application Development', 'IT305', 2)
ON DUPLICATE KEY UPDATE `course_name`=VALUES(`course_name`);

-- 5. Insert Sample Enrollments
INSERT INTO `enrollments` (`enrollment_id`, `student_id`, `course_id`) VALUES
(1, 1, 1), -- Alice in CS401
(2, 1, 2), -- Alice in CS302
(3, 2, 1), -- Bob in CS401
(4, 2, 2), -- Bob in CS302
(5, 3, 3)  -- Charlie in IT305
ON DUPLICATE KEY UPDATE `student_id`=VALUES(`student_id`);

-- 6. Insert Sample Attendance Sessions
INSERT INTO `attendance_sessions` (`session_id`, `course_id`, `attendance_date`) VALUES
(1, 1, '2026-11-01'),
(2, 1, '2026-11-03'),
(3, 2, '2026-11-02'),
(4, 3, '2026-11-02')
ON DUPLICATE KEY UPDATE `attendance_date`=VALUES(`attendance_date`);

-- 7. Insert Sample Attendance Records
INSERT INTO `attendance_records` (`record_id`, `session_id`, `student_id`, `attendance_status`) VALUES
(1, 1, 1, 'Present'),
(2, 1, 2, 'Present'),
(3, 2, 1, 'Present'),
(4, 2, 2, 'Absent'),
(5, 3, 1, 'Present'),
(6, 3, 2, 'Late'),
(7, 4, 3, 'Present')
ON DUPLICATE KEY UPDATE `attendance_status`=VALUES(`attendance_status`);

-- 8. Insert Sample Assessments
INSERT INTO `assessments` (`assessment_id`, `course_id`, `assessment_name`, `maximum_marks`) VALUES
(1, 1, 'Midterm Examination', 50.00),
(2, 1, 'Quiz 1: Cloud Storage', 20.00),
(3, 2, 'Midterm Examination', 50.00),
(4, 3, 'Project Milestone 1', 30.00)
ON DUPLICATE KEY UPDATE `maximum_marks`=VALUES(`maximum_marks`);

-- 9. Insert Sample Marks
INSERT INTO `marks` (`mark_id`, `assessment_id`, `student_id`, `obtained_marks`) VALUES
(1, 1, 1, 46.50), -- Alice in CS401 Midterm
(2, 1, 2, 39.00), -- Bob in CS401 Midterm
(3, 2, 1, 19.00), -- Alice in CS401 Quiz 1
(4, 2, 2, 16.50), -- Bob in CS401 Quiz 1
(5, 3, 1, 48.00), -- Alice in CS302 Midterm
(6, 4, 3, 27.50)  -- Charlie in IT305 Milestone
ON DUPLICATE KEY UPDATE `obtained_marks`=VALUES(`obtained_marks`);

-- 10. Insert Sample Assignments
INSERT INTO `assignments` (`assignment_id`, `course_id`, `title`, `description`, `deadline`, `file_location`) VALUES
(1, 1, 'Deploy AWS Auto-scaling Cluster', 'Set up Terraform configuration for multi-region EC2 and ALB.', '2026-11-30 23:59:59', '/uploads/assignments/cs401_assign1.pdf'),
(2, 2, 'Database Normalization & Indexing Case Study', 'Normalize unnormalized retail records to 3NF/BCNF.', '2026-12-05 23:59:59', '/uploads/assignments/cs302_assign1.pdf'),
(3, 3, 'Flask REST API Implementation', 'Build authentication and resource endpoints with Flask-SQLAlchemy.', '2026-12-10 23:59:59', '/uploads/assignments/it305_assign1.pdf')
ON DUPLICATE KEY UPDATE `title`=VALUES(`title`);

-- 11. Insert Sample Submissions
INSERT INTO `submissions` (`submission_id`, `assignment_id`, `student_id`, `submission_file`, `submission_date`, `status`) VALUES
(1, 1, 1, '/uploads/submissions/cs401_a1_alice.zip', '2026-11-28 14:32:10', 'Submitted'),
(2, 1, 2, '/uploads/submissions/cs401_a1_bob.zip', '2026-11-30 23:45:12', 'Submitted'),
(3, 2, 1, '/uploads/submissions/cs302_a1_alice.pdf', '2026-12-04 18:20:00', 'Submitted')
ON DUPLICATE KEY UPDATE `status`=VALUES(`status`);
