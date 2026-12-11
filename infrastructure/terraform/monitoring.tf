# ==============================================================================
# Cloud-Based Student Academic Management System
# Amazon CloudWatch Monitoring Infrastructure
# ==============================================================================

# ------------------------------------------------------------------------------
# 1. IAM Policy Attachment for CloudWatch Agent
# ------------------------------------------------------------------------------
resource "aws_iam_role_policy_attachment" "app_server_cw_agent" {
  role       = aws_iam_role.app_server_role.name
  policy_arn = "arn:aws:iam::aws:policy/CloudWatchAgentServerPolicy"
}

# ------------------------------------------------------------------------------
# 2. CloudWatch Log Groups (14-day retention)
# ------------------------------------------------------------------------------
resource "aws_cloudwatch_log_group" "gunicorn_error" {
  name              = "/aws/ec2/${var.project_name}-${var.environment}/gunicorn-error"
  retention_in_days = 14

  tags = {
    Name        = "${var.project_name}-${var.environment}-gunicorn-error"
    Application = "StudentAcademicManagement"
    Component   = "Gunicorn"
  }
}

resource "aws_cloudwatch_log_group" "nginx_error" {
  name              = "/aws/ec2/${var.project_name}-${var.environment}/nginx-error"
  retention_in_days = 14

  tags = {
    Name        = "${var.project_name}-${var.environment}-nginx-error"
    Application = "StudentAcademicManagement"
    Component   = "Nginx"
  }
}

# ------------------------------------------------------------------------------
# 3. CloudWatch Metric Alarms
# ------------------------------------------------------------------------------

# Alarm 1: EC2 High CPU Utilization (>= 80% for 2 consecutive 5-min periods = 10 min)
resource "aws_cloudwatch_metric_alarm" "ec2_high_cpu" {
  alarm_name          = "${var.project_name}-${var.environment}-ec2-high-cpu"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 2
  metric_name         = "CPUUtilization"
  namespace           = "AWS/EC2"
  period              = 300
  statistic           = "Average"
  threshold           = 80
  alarm_description   = "EC2 CPU utilization is >= 80% for 10 consecutive minutes"
  treat_missing_data  = "missing"

  dimensions = {
    InstanceId = aws_instance.app_server.id
  }

  tags = {
    Name        = "${var.project_name}-${var.environment}-ec2-high-cpu"
    Application = "StudentAcademicManagement"
  }
}

# Alarm 2: EC2 Low Memory (>= 85% used for 2 consecutive 5-min periods = 10 min)
resource "aws_cloudwatch_metric_alarm" "ec2_low_memory" {
  alarm_name          = "${var.project_name}-${var.environment}-ec2-low-memory"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 2
  metric_name         = "mem_used_percent"
  namespace           = "CWAgent"
  period              = 300
  statistic           = "Average"
  threshold           = 85
  alarm_description   = "EC2 memory utilization is >= 85% for 10 consecutive minutes"
  treat_missing_data  = "missing"

  dimensions = {
    InstanceId = aws_instance.app_server.id
  }

  tags = {
    Name        = "${var.project_name}-${var.environment}-ec2-low-memory"
    Application = "StudentAcademicManagement"
  }
}

# Alarm 3: EC2 Low Disk Space (>= 85% disk used on root filesystem)
resource "aws_cloudwatch_metric_alarm" "ec2_low_disk" {
  alarm_name          = "${var.project_name}-${var.environment}-ec2-low-disk"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = "disk_used_percent"
  namespace           = "CWAgent"
  period              = 300
  statistic           = "Average"
  threshold           = 85
  alarm_description   = "EC2 root filesystem disk utilization is >= 85%"
  treat_missing_data  = "missing"

  dimensions = {
    InstanceId = aws_instance.app_server.id
    path       = "/"
    fstype     = "xfs"
  }

  tags = {
    Name        = "${var.project_name}-${var.environment}-ec2-low-disk"
    Application = "StudentAcademicManagement"
  }
}

# Alarm 4: EC2 Instance Health (StatusCheckFailed >= 1 for 1 period)
resource "aws_cloudwatch_metric_alarm" "ec2_status_check" {
  alarm_name          = "${var.project_name}-${var.environment}-ec2-status-check"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = "StatusCheckFailed"
  namespace           = "AWS/EC2"
  period              = 60
  statistic           = "Maximum"
  threshold           = 1
  alarm_description   = "EC2 instance status check failed (StatusCheckFailed >= 1)"
  treat_missing_data  = "missing"

  dimensions = {
    InstanceId = aws_instance.app_server.id
  }

  tags = {
    Name        = "${var.project_name}-${var.environment}-ec2-status-check"
    Application = "StudentAcademicManagement"
  }
}

# Alarm 5: RDS Low Free Storage Space (<= 3 GB free storage)
resource "aws_cloudwatch_metric_alarm" "rds_low_free_storage" {
  alarm_name          = "${var.project_name}-${var.environment}-rds-low-free-storage"
  comparison_operator = "LessThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = "FreeStorageSpace"
  namespace           = "AWS/RDS"
  period              = 300
  statistic           = "Average"
  threshold           = 3221225472 # 3 GB in bytes
  alarm_description   = "RDS free storage space is <= 3 GB remaining"
  treat_missing_data  = "missing"

  dimensions = {
    DBInstanceIdentifier = aws_db_instance.db.identifier
  }

  tags = {
    Name        = "${var.project_name}-${var.environment}-rds-low-free-storage"
    Application = "StudentAcademicManagement"
  }
}

# ------------------------------------------------------------------------------
# 4. CloudWatch Dashboard
# ------------------------------------------------------------------------------
resource "aws_cloudwatch_dashboard" "main" {
  dashboard_name = "StudentAcademicManagement-Dashboard"

  dashboard_body = jsonencode({
    widgets = [
      # Row 1: EC2 Metrics
      {
        type   = "metric"
        x      = 0
        y      = 0
        width  = 6
        height = 6
        properties = {
          metrics = [
            ["AWS/EC2", "CPUUtilization", "InstanceId", aws_instance.app_server.id, { "label" : "EC2 CPU Utilization" }]
          ]
          period  = 300
          stat    = "Average"
          region  = var.aws_region
          title   = "EC2 CPU Utilization (%)"
          view    = "timeSeries"
          stacked = false
          yAxis = {
            left = {
              min = 0
              max = 100
            }
          }
        }
      },
      {
        type   = "metric"
        x      = 6
        y      = 0
        width  = 6
        height = 6
        properties = {
          metrics = [
            ["CWAgent", "mem_used_percent", "InstanceId", aws_instance.app_server.id, { "label" : "EC2 Memory Used" }]
          ]
          period  = 300
          stat    = "Average"
          region  = var.aws_region
          title   = "EC2 Memory Utilization (%)"
          view    = "timeSeries"
          stacked = false
          yAxis = {
            left = {
              min = 0
              max = 100
            }
          }
        }
      },
      {
        type   = "metric"
        x      = 12
        y      = 0
        width  = 6
        height = 6
        properties = {
          metrics = [
            ["CWAgent", "disk_used_percent", "InstanceId", aws_instance.app_server.id, "path", "/", "fstype", "xfs", { "label" : "Root Disk Used" }]
          ]
          period  = 300
          stat    = "Average"
          region  = var.aws_region
          title   = "EC2 Root Disk Utilization (%)"
          view    = "timeSeries"
          stacked = false
          yAxis = {
            left = {
              min = 0
              max = 100
            }
          }
        }
      },
      {
        type   = "metric"
        x      = 18
        y      = 0
        width  = 6
        height = 6
        properties = {
          metrics = [
            ["AWS/EC2", "StatusCheckFailed", "InstanceId", aws_instance.app_server.id, { "label" : "Status Check Failed", "color" : "#d62728" }]
          ]
          period  = 60
          stat    = "Maximum"
          region  = var.aws_region
          title   = "EC2 Status Check Failed"
          view    = "timeSeries"
          stacked = false
          yAxis = {
            left = {
              min = 0
            }
          }
        }
      },

      # Row 2: RDS Metrics
      {
        type   = "metric"
        x      = 0
        y      = 6
        width  = 8
        height = 6
        properties = {
          metrics = [
            ["AWS/RDS", "CPUUtilization", "DBInstanceIdentifier", aws_db_instance.db.identifier, { "label" : "RDS CPU Utilization" }]
          ]
          period  = 300
          stat    = "Average"
          region  = var.aws_region
          title   = "RDS CPU Utilization (%)"
          view    = "timeSeries"
          stacked = false
          yAxis = {
            left = {
              min = 0
              max = 100
            }
          }
        }
      },
      {
        type   = "metric"
        x      = 8
        y      = 6
        width  = 8
        height = 6
        properties = {
          metrics = [
            ["AWS/RDS", "FreeStorageSpace", "DBInstanceIdentifier", aws_db_instance.db.identifier, { "label" : "Free Storage Space (Bytes)" }]
          ]
          period  = 300
          stat    = "Average"
          region  = var.aws_region
          title   = "RDS Free Storage Space (Bytes)"
          view    = "timeSeries"
          stacked = false
        }
      },
      {
        type   = "metric"
        x      = 16
        y      = 6
        width  = 8
        height = 6
        properties = {
          metrics = [
            ["AWS/RDS", "DatabaseConnections", "DBInstanceIdentifier", aws_db_instance.db.identifier, { "label" : "Active DB Connections" }]
          ]
          period  = 300
          stat    = "Average"
          region  = var.aws_region
          title   = "RDS Database Connections"
          view    = "timeSeries"
          stacked = false
        }
      },

      # Row 3: Log Widgets
      {
        type   = "log"
        x      = 0
        y      = 12
        width  = 12
        height = 6
        properties = {
          query  = "SOURCE '${aws_cloudwatch_log_group.gunicorn_error.name}' | fields @timestamp, @message | sort @timestamp desc | limit 25"
          region = var.aws_region
          title  = "Recent Application Error Logs (Gunicorn/Flask)"
          view   = "table"
        }
      },
      {
        type   = "log"
        x      = 12
        y      = 12
        width  = 12
        height = 6
        properties = {
          query  = "SOURCE '${aws_cloudwatch_log_group.nginx_error.name}' | fields @timestamp, @message | sort @timestamp desc | limit 25"
          region = var.aws_region
          title  = "Recent Web Server Error Logs (Nginx)"
          view   = "table"
        }
      }
    ]
  })
}
