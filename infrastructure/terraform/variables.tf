variable "aws_region" {
  description = "The target AWS region for provisioning network infrastructure."
  type        = string
  default     = "ap-south-1"
}

variable "project_name" {
  description = "Project identifier prefix used for naming and tagging resources."
  type        = string
  default     = "student-academic-mgmt"
}

variable "environment" {
  description = "Deployment environment name (e.g., dev, staging, prod)."
  type        = string
  default     = "dev"
}

# ------------------------------------------------------------------------------
# VPC and Subnet CIDRs
# ------------------------------------------------------------------------------
variable "vpc_cidr" {
  description = "CIDR block for the Virtual Private Cloud (VPC)."
  type        = string
  default     = "10.0.0.0/16"
}

variable "public_subnet_cidr" {
  description = "CIDR block for the public application subnet."
  type        = string
  default     = "10.0.1.0/24"
}

variable "public_subnet_az" {
  description = "Availability Zone for the public subnet."
  type        = string
  default     = "ap-south-1a"
}

variable "private_subnet_1_cidr" {
  description = "CIDR block for the first private database subnet."
  type        = string
  default     = "10.0.11.0/24"
}

variable "private_subnet_1_az" {
  description = "Availability Zone for the first private subnet."
  type        = string
  default     = "ap-south-1a"
}

variable "private_subnet_2_cidr" {
  description = "CIDR block for the second private database subnet (different AZ)."
  type        = string
  default     = "10.0.12.0/24"
}

variable "private_subnet_2_az" {
  description = "Availability Zone for the second private subnet."
  type        = string
  default     = "ap-south-1b"
}

# ------------------------------------------------------------------------------
# Security & Access Control
# ------------------------------------------------------------------------------
variable "admin_ip" {
  description = "The public IPv4 address of the administrator authorized for SSH access (port 22). Must be specified in terraform.tfvars."
  type        = string

  validation {
    condition     = can(cidrhost(endswith(var.admin_ip, "/32") ? var.admin_ip : "${var.admin_ip}/32", 0))
    error_message = "The admin_ip must be a valid IPv4 address (e.g., 198.51.100.25 or 198.51.100.25/32)."
  }
}

# ------------------------------------------------------------------------------
# EC2 Application Server Configuration
# ------------------------------------------------------------------------------
variable "instance_type" {
  description = "EC2 instance type for the application server."
  type        = string
  default     = "t3.micro"
}

variable "key_name" {
  description = "EC2 Key Pair name for SSH access."
  type        = string
  default     = "student-academic-dev-key"
}

variable "root_volume_size" {
  description = "Size of the root EBS volume in GB."
  type        = number
  default     = 10
}

# ------------------------------------------------------------------------------
# Amazon RDS MySQL Database Configuration
# ------------------------------------------------------------------------------
variable "db_engine_version" {
  description = "MySQL database engine version."
  type        = string
  default     = "8.0"
}

variable "db_instance_class" {
  description = "RDS DB instance class."
  type        = string
  default     = "db.t3.micro"
}

variable "db_allocated_storage" {
  description = "Allocated storage capacity in GB for the RDS instance."
  type        = number
  default     = 20
}

variable "db_name" {
  description = "The initial database name created on the RDS instance."
  type        = string
  default     = "student_academic_management"
}

variable "db_username" {
  description = "Master username for the RDS MySQL database."
  type        = string
  default     = "sam_admin"
}

variable "db_backup_retention_period" {
  description = "Automated backup retention period in days."
  type        = number
  default     = 1
}

variable "db_deletion_protection" {
  description = "Enable or disable deletion protection on the RDS instance."
  type        = bool
  default     = true
}

variable "db_auto_minor_version_upgrade" {
  description = "Indicates that minor engine upgrades will be applied automatically."
  type        = bool
  default     = true
}
