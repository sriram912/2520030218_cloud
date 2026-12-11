-- ==============================================================================
-- Migration v2: Additive columns for Student Academic Management System
-- Purpose: Support student self-registration, profile management, and account activation
-- Target Database: MySQL 8.0 (student_academic_management)
-- ==============================================================================

USE `student_academic_management`;

-- 1. Add department, year_of_study, and profile_picture to students table
SET @exist_dept := (SELECT count(*) FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'students' AND column_name = 'department');
SET @sql_dept := IF(@exist_dept = 0, 'ALTER TABLE students ADD COLUMN department VARCHAR(100) DEFAULT "Computer Science & Engineering" AFTER section', 'SELECT "department exists"');
PREPARE stmt FROM @sql_dept; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @exist_year := (SELECT count(*) FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'students' AND column_name = 'year_of_study');
SET @sql_year := IF(@exist_year = 0, 'ALTER TABLE students ADD COLUMN year_of_study INT DEFAULT 3 AFTER department', 'SELECT "year_of_study exists"');
PREPARE stmt FROM @sql_year; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @exist_pic := (SELECT count(*) FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'students' AND column_name = 'profile_picture');
SET @sql_pic := IF(@exist_pic = 0, 'ALTER TABLE students ADD COLUMN profile_picture VARCHAR(255) NULL AFTER year_of_study', 'SELECT "profile_picture exists"');
PREPARE stmt FROM @sql_pic; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- 2. Add is_active and profile_picture to users table
SET @exist_active := (SELECT count(*) FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'users' AND column_name = 'is_active');
SET @sql_active := IF(@exist_active = 0, 'ALTER TABLE users ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT TRUE AFTER role', 'SELECT "is_active exists"');
PREPARE stmt FROM @sql_active; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @exist_user_pic := (SELECT count(*) FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'users' AND column_name = 'profile_picture');
SET @sql_user_pic := IF(@exist_user_pic = 0, 'ALTER TABLE users ADD COLUMN profile_picture VARCHAR(255) NULL AFTER is_active', 'SELECT "profile_picture exists"');
PREPARE stmt FROM @sql_user_pic; EXECUTE stmt; DEALLOCATE PREPARE stmt;
