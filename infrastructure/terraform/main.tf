# ==============================================================================
# Cloud-Based Student Academic Management System
# AWS Networking Infrastructure - Terraform Configuration
# Region: ap-south-1 (Mumbai)
# ==============================================================================

# ------------------------------------------------------------------------------
# 1. AWS VPC
# ------------------------------------------------------------------------------
resource "aws_vpc" "main" {
  cidr_block           = var.vpc_cidr
  enable_dns_hostnames = true
  enable_dns_support   = true

  tags = {
    Name = "${var.project_name}-${var.environment}-vpc"
  }
}

# ------------------------------------------------------------------------------
# 2. Internet Gateway
# ------------------------------------------------------------------------------
resource "aws_internet_gateway" "igw" {
  vpc_id = aws_vpc.main.id

  tags = {
    Name = "${var.project_name}-${var.environment}-igw"
  }
}

# ------------------------------------------------------------------------------
# 3. Subnets
# ------------------------------------------------------------------------------

# Public Subnet (Application / Web tier)
resource "aws_subnet" "public" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = var.public_subnet_cidr
  availability_zone       = var.public_subnet_az
  map_public_ip_on_launch = true

  tags = {
    Name = "${var.project_name}-${var.environment}-public-subnet"
    Tier = "Public"
  }
}

# Private Subnet 1 (Database tier - AZ 1)
resource "aws_subnet" "private_1" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = var.private_subnet_1_cidr
  availability_zone       = var.private_subnet_1_az
  map_public_ip_on_launch = false

  tags = {
    Name = "${var.project_name}-${var.environment}-private-subnet-1"
    Tier = "Private"
  }
}

# Private Subnet 2 (Database tier - AZ 2 for Multi-AZ support)
resource "aws_subnet" "private_2" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = var.private_subnet_2_cidr
  availability_zone       = var.private_subnet_2_az
  map_public_ip_on_launch = false

  tags = {
    Name = "${var.project_name}-${var.environment}-private-subnet-2"
    Tier = "Private"
  }
}

# ------------------------------------------------------------------------------
# 4. Route Tables & Associations
# ------------------------------------------------------------------------------

# Public Route Table (Direct Internet Gateway Route)
resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.igw.id
  }

  tags = {
    Name = "${var.project_name}-${var.environment}-public-rt"
  }
}

# Associate Public Subnet with Public Route Table
resource "aws_route_table_association" "public" {
  subnet_id      = aws_subnet.public.id
  route_table_id = aws_route_table.public.id
}

# Private Route Table (Isolated: No NAT Gateway, No Internet Route)
resource "aws_route_table" "private" {
  vpc_id = aws_vpc.main.id

  tags = {
    Name = "${var.project_name}-${var.environment}-private-rt"
  }
}

# Associate Private Subnet 1 with Private Route Table
resource "aws_route_table_association" "private_1" {
  subnet_id      = aws_subnet.private_1.id
  route_table_id = aws_route_table.private.id
}

# Associate Private Subnet 2 with Private Route Table
resource "aws_route_table_association" "private_2" {
  subnet_id      = aws_subnet.private_2.id
  route_table_id = aws_route_table.private.id
}

# ------------------------------------------------------------------------------
# 5. Database Subnet Group (for RDS MySQL instances)
# ------------------------------------------------------------------------------
resource "aws_db_subnet_group" "db_subnet_group" {
  name        = "${var.project_name}-${var.environment}-db-subnet-group"
  description = "Database subnet group spanning two private subnets across different AZs"
  subnet_ids  = [aws_subnet.private_1.id, aws_subnet.private_2.id]

  tags = {
    Name = "${var.project_name}-${var.environment}-db-subnet-group"
  }
}

# ------------------------------------------------------------------------------
# 6. Application Security Group
# ------------------------------------------------------------------------------
resource "aws_security_group" "app_sg" {
  name        = "${var.project_name}-${var.environment}-app-sg"
  description = "Security group for application tier: allows HTTP, HTTPS, and restricted admin SSH"
  vpc_id      = aws_vpc.main.id

  # Allow SSH strictly from configured administrator IP restricted to /32
  ingress {
    description = "Allow inbound SSH strictly from administrator IP"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = [endswith(var.admin_ip, "/32") ? var.admin_ip : "${var.admin_ip}/32"]
  }

  # Standard outbound egress rule (required for Cloudflare Tunnel outbound connection to Cloudflare edge)
  egress {
    description = "Allow all outbound traffic"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "${var.project_name}-${var.environment}-app-sg"
  }
}

# ------------------------------------------------------------------------------
# 7. Database Security Group
# ------------------------------------------------------------------------------
resource "aws_security_group" "db_sg" {
  name        = "${var.project_name}-${var.environment}-db-sg"
  description = "Security group for database tier: allows MySQL 3306 strictly from application security group"
  vpc_id      = aws_vpc.main.id

  # Allow MySQL traffic strictly from the Application Security Group
  ingress {
    description     = "Allow MySQL 3306 inbound exclusively from Application Security Group"
    from_port       = 3306
    to_port         = 3306
    protocol        = "tcp"
    security_groups = [aws_security_group.app_sg.id]
  }

  # Egress rule for database tier (restricted within VPC)
  egress {
    description = "Allow outbound response traffic within VPC"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = [var.vpc_cidr]
  }

  tags = {
    Name = "${var.project_name}-${var.environment}-db-sg"
  }
}

# ------------------------------------------------------------------------------
# 8. Data Source: Amazon Linux 2023 AMI
# ------------------------------------------------------------------------------
data "aws_ami" "amazon_linux_2023" {
  most_recent = true
  owners      = ["amazon"]

  filter {
    name   = "name"
    values = ["al2023-ami-2023.*-x86_64"]
  }

  filter {
    name   = "state"
    values = ["available"]
  }
}

# ------------------------------------------------------------------------------
# 9. EC2 Application Server
# ------------------------------------------------------------------------------
resource "aws_instance" "app_server" {
  ami                         = "ami-0130477f3b4502061"
  instance_type               = var.instance_type
  key_name                    = var.key_name
  subnet_id                   = aws_subnet.public.id
  vpc_security_group_ids      = [aws_security_group.app_sg.id]
  iam_instance_profile        = aws_iam_instance_profile.app_server_profile.name
  associate_public_ip_address = true

  root_block_device {
    volume_size           = var.root_volume_size
    volume_type           = "gp3"
    encrypted             = true
    delete_on_termination = true

    tags = {
      Name = "${var.project_name}-${var.environment}-app-server-root"
    }
  }

  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  user_data = <<-EOF
              #!/bin/bash
              set -e

              # Update packages
              dnf update -y

              # Install Python 3, Git, and Nginx
              dnf install -y python3 python3-pip git nginx

              # Enable and start Nginx service
              systemctl enable nginx
              systemctl start nginx

              # Verification landing page
              echo "<h1>Student Academic Management System - Application Server</h1><p>Nginx, Python 3, and Git installed successfully.</p>" > /usr/share/nginx/html/index.html
              EOF

  tags = {
    Name = "${var.project_name}-${var.environment}-app-server"
    Role = "ApplicationServer"
  }

  lifecycle {
    ignore_changes = [associate_public_ip_address]
  }
}

# ------------------------------------------------------------------------------
# 10. Amazon RDS MySQL Database
# ------------------------------------------------------------------------------
resource "aws_db_instance" "db" {
  identifier          = "${var.project_name}-${var.environment}-mysql"
  engine              = "mysql"
  engine_version      = var.db_engine_version
  instance_class      = var.db_instance_class
  allocated_storage   = var.db_allocated_storage
  storage_type        = "gp3"
  storage_encrypted   = true
  multi_az            = false
  publicly_accessible = false

  db_name                     = var.db_name
  username                    = var.db_username
  manage_master_user_password = true # RDS-managed master credentials via AWS Secrets Manager

  db_subnet_group_name   = aws_db_subnet_group.db_subnet_group.name
  vpc_security_group_ids = [aws_security_group.db_sg.id]

  backup_retention_period    = var.db_backup_retention_period
  deletion_protection        = var.db_deletion_protection
  auto_minor_version_upgrade = var.db_auto_minor_version_upgrade
  skip_final_snapshot        = false
  final_snapshot_identifier  = "${var.project_name}-${var.environment}-mysql-final-snapshot"

  tags = {
    Name = "${var.project_name}-${var.environment}-mysql"
    Role = "Database"
  }
}

# ------------------------------------------------------------------------------
# 11. IAM Role for EC2 Application Server
# Grants the EC2 instance permission to retrieve the RDS master secret
# from AWS Secrets Manager, following least-privilege principles.
# ------------------------------------------------------------------------------

# Trust policy: allow EC2 service to assume this role
data "aws_iam_policy_document" "ec2_assume_role" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

# IAM Role
resource "aws_iam_role" "app_server_role" {
  name               = "${var.project_name}-${var.environment}-app-server-role"
  assume_role_policy = data.aws_iam_policy_document.ec2_assume_role.json

  tags = {
    Name = "${var.project_name}-${var.environment}-app-server-role"
    Role = "ApplicationServer"
  }
}

# IAM Policy: least-privilege access to retrieve only the RDS master secret
data "aws_caller_identity" "current" {}

data "aws_iam_policy_document" "rds_secret_read" {
  statement {
    sid       = "AllowGetRDSMasterSecret"
    effect    = "Allow"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_db_instance.db.master_user_secret[0].secret_arn]
  }

  statement {
    sid       = "AllowCreateApplicationSecret"
    effect    = "Allow"
    actions   = ["secretsmanager:CreateSecret"]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "secretsmanager:Name"
      values   = ["${var.project_name}-${var.environment}-app-db-credentials"]
    }
  }

  statement {
    sid    = "AllowReadApplicationSecret"
    effect = "Allow"

    actions = [
      "secretsmanager:GetSecretValue",
      "secretsmanager:DescribeSecret"
    ]

    resources = [
      "arn:aws:secretsmanager:${var.aws_region}:${data.aws_caller_identity.current.account_id}:secret:${var.project_name}-${var.environment}-app-db-credentials-*"
    ]
  }

  statement {
    sid    = "AllowS3StorageAccess"
    effect = "Allow"

    actions = [
      "s3:PutObject",
      "s3:GetObject",
      "s3:DeleteObject",
      "s3:ListBucket"
    ]

    resources = [
      aws_s3_bucket.storage.arn,
      "${aws_s3_bucket.storage.arn}/*"
    ]
  }
}

resource "aws_iam_policy" "rds_secret_read" {
  name        = "${var.project_name}-${var.environment}-rds-secret-read"
  description = "Allows EC2 app server to retrieve the RDS master user secret from Secrets Manager"
  policy      = data.aws_iam_policy_document.rds_secret_read.json

  tags = {
    Name = "${var.project_name}-${var.environment}-rds-secret-read"
  }
}

# Attach the policy to the role
resource "aws_iam_role_policy_attachment" "app_server_rds_secret" {
  role       = aws_iam_role.app_server_role.name
  policy_arn = aws_iam_policy.rds_secret_read.arn
}

# Instance Profile wrapping the role
resource "aws_iam_instance_profile" "app_server_profile" {
  name = "${var.project_name}-${var.environment}-app-server-profile"
  role = aws_iam_role.app_server_role.name

  tags = {
    Name = "${var.project_name}-${var.environment}-app-server-profile"
  }
}

# ------------------------------------------------------------------------------
# 12. Amazon S3 Storage for Assignments & Submissions
# ------------------------------------------------------------------------------
resource "aws_s3_bucket" "storage" {
  bucket        = "${var.project_name}-${var.environment}-storage-${data.aws_caller_identity.current.account_id}"
  force_destroy = false

  tags = {
    Name = "${var.project_name}-${var.environment}-storage"
    Role = "ApplicationStorage"
  }
}

# Block all public access (100% private bucket)
resource "aws_s3_bucket_public_access_block" "storage" {
  bucket = aws_s3_bucket.storage.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# Default server-side encryption (SSE-S3 / AES256)
resource "aws_s3_bucket_server_side_encryption_configuration" "storage" {
  bucket = aws_s3_bucket.storage.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# Enable bucket versioning for disaster recovery & overwrite protection
resource "aws_s3_bucket_versioning" "storage" {
  bucket = aws_s3_bucket.storage.id

  versioning_configuration {
    status = "Enabled"
  }
}

