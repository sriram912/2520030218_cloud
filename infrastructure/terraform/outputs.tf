# ==============================================================================
# Outputs for AWS Networking Infrastructure
# ==============================================================================

output "vpc_id" {
  description = "The ID of the provisioned Virtual Private Cloud (VPC)."
  value       = aws_vpc.main.id
}

output "vpc_cidr_block" {
  description = "The CIDR block allocated to the VPC."
  value       = aws_vpc.main.cidr_block
}

output "internet_gateway_id" {
  description = "The ID of the Internet Gateway attached to the VPC."
  value       = aws_internet_gateway.igw.id
}

output "public_subnet_id" {
  description = "The ID of the public subnet hosting the application."
  value       = aws_subnet.public.id
}

output "private_subnet_ids" {
  description = "List of IDs for the private database subnets across AZs."
  value = [
    aws_subnet.private_1.id,
    aws_subnet.private_2.id
  ]
}

output "public_route_table_id" {
  description = "The ID of the public route table routed to the Internet Gateway."
  value       = aws_route_table.public.id
}

output "private_route_table_id" {
  description = "The ID of the isolated private route table."
  value       = aws_route_table.private.id
}

output "app_security_group_id" {
  description = "The ID of the Application Security Group (HTTP/HTTPS/Admin SSH)."
  value       = aws_security_group.app_sg.id
}

output "db_security_group_id" {
  description = "The ID of the Database Security Group (MySQL 3306 from App SG only)."
  value       = aws_security_group.db_sg.id
}

output "db_subnet_group_name" {
  description = "The name of the RDS DB Subnet Group across private subnets."
  value       = aws_db_subnet_group.db_subnet_group.name
}

# ------------------------------------------------------------------------------
# EC2 Application Server Outputs
# ------------------------------------------------------------------------------
output "ec2_instance_id" {
  description = "The ID of the EC2 application server instance."
  value       = aws_instance.app_server.id
}

output "ec2_public_ip" {
  description = "The public IPv4 address assigned to the EC2 application server."
  value       = aws_instance.app_server.public_ip
}

output "app_url" {
  description = "The HTTP URL to access the application server web interface."
  value       = "http://${aws_instance.app_server.public_ip}"
}

# ------------------------------------------------------------------------------
# Amazon RDS MySQL Database Outputs
# ------------------------------------------------------------------------------
output "rds_endpoint" {
  description = "Connection endpoint for the RDS MySQL instance."
  value       = aws_db_instance.db.endpoint
}

output "rds_port" {
  description = "The database port MySQL is listening on."
  value       = aws_db_instance.db.port
}

output "rds_database_name" {
  description = "The name of the initial database on the RDS MySQL instance."
  value       = aws_db_instance.db.db_name
}

output "rds_master_user_secret_arn" {
  description = "ARN of the AWS Secrets Manager secret storing the RDS master password."
  value       = aws_db_instance.db.master_user_secret[0].secret_arn
}

# ------------------------------------------------------------------------------
# IAM Outputs
# ------------------------------------------------------------------------------
output "iam_role_arn" {
  description = "ARN of the IAM role attached to the EC2 application server."
  value       = aws_iam_role.app_server_role.arn
}

output "iam_instance_profile_arn" {
  description = "ARN of the IAM instance profile for the EC2 application server."
  value       = aws_iam_instance_profile.app_server_profile.arn
}

output "iam_policy_arn" {
  description = "ARN of the IAM policy granting Secrets Manager read access."
  value       = aws_iam_policy.rds_secret_read.arn
}

# ------------------------------------------------------------------------------
# Amazon S3 Storage Outputs
# ------------------------------------------------------------------------------
output "s3_bucket_name" {
  description = "Name of the provisioned Amazon S3 bucket for assignment and submission storage."
  value       = aws_s3_bucket.storage.id
}

output "s3_bucket_arn" {
  description = "ARN of the provisioned Amazon S3 storage bucket."
  value       = aws_s3_bucket.storage.arn
}

# ------------------------------------------------------------------------------
# Amazon CloudWatch Monitoring Outputs
# ------------------------------------------------------------------------------
output "cloudwatch_dashboard_name" {
  description = "Name of the provisioned CloudWatch dashboard."
  value       = aws_cloudwatch_dashboard.main.dashboard_name
}

output "cloudwatch_log_group_gunicorn" {
  description = "Name of the CloudWatch log group for Gunicorn/Flask errors."
  value       = aws_cloudwatch_log_group.gunicorn_error.name
}

output "cloudwatch_log_group_nginx" {
  description = "Name of the CloudWatch log group for Nginx errors."
  value       = aws_cloudwatch_log_group.nginx_error.name
}

output "cloudwatch_alarms" {
  description = "Map of provisioned CloudWatch metric alarm ARNs."
  value = {
    ec2_high_cpu         = aws_cloudwatch_metric_alarm.ec2_high_cpu.arn
    ec2_low_memory       = aws_cloudwatch_metric_alarm.ec2_low_memory.arn
    ec2_low_disk         = aws_cloudwatch_metric_alarm.ec2_low_disk.arn
    ec2_status_check     = aws_cloudwatch_metric_alarm.ec2_status_check.arn
    rds_low_free_storage = aws_cloudwatch_metric_alarm.rds_low_free_storage.arn
  }
}

