# Architecture Diagrams (Mermaid & Vector SVG)

This folder contains the official architecture diagrams for the **Cloud-Based Student Academic Management System**.

---

## 1. Overall AWS Infrastructure Architecture

Vector Image: [overall_aws_architecture.svg](file:///c:/Users/sriram/OneDrive/Desktop/cloud/documentation/final-report/architecture_diagrams/overall_aws_architecture.svg)

```mermaid
graph TD
    subgraph Users["End Users & Management"]
        Client["Browser (Students & Faculty)"]
        Admin["Administrator (SSH:22)"]
    end

    subgraph AWS_Cloud["AWS Cloud (Region: ap-south-1 Mumbai)"]
        IGW["Internet Gateway (igw)"]

        subgraph VPC["VPC: student-academic-mgmt-dev-vpc (10.0.0.0/16)"]
            subgraph PublicSubnet["Public Subnet (10.0.1.0/24 - AZ 1a)"]
                AppSG["App Security Group (HTTP:80, HTTPS:443, Admin SSH:22)"]
                subgraph EC2["EC2 Instance (t3.micro - Amazon Linux 2023)"]
                    Nginx["Nginx Reverse Proxy (:80)"]
                    Gunicorn["Gunicorn WSGI Master (:8000)"]
                    Flask["Flask Application (Python 3.12)"]
                    CWAgent["Amazon CloudWatch Agent"]
                end
            end

            subgraph PrivateSubnets["Private DB Subnets (Isolated)"]
                DBSG["DB Security Group (MySQL:3306 from App SG only)"]
                RDS["Amazon RDS MySQL 8.0 (db.t3.micro)<br/>Multi-AZ Subnet Group"]
            end
        end

        subgraph AWS_Managed["AWS Managed Services"]
            S3["Amazon S3 Bucket<br/>(100% Private, SSE-AES256, Versioning)"]
            SecretsManager["AWS Secrets Manager<br/>(RDS App User Credentials)"]
            CloudWatch["Amazon CloudWatch<br/>(Dashboard, Metrics, 5 Alarms, Logs)"]
        end

        IAM["IAM Role & Instance Profile<br/>(student-academic-mgmt-dev-app-server-role)"]
    end

    Client -->|HTTP :80| IGW
    Admin -->|SSH :22| IGW
    IGW --> Nginx
    Nginx -->|Proxy Pass :8000| Gunicorn
    Gunicorn --> Flask
    Flask -->|SQLAlchemy / PyMySQL :3306| RDS
    Flask -->|Boto3 PutObject / GetObject| S3
    Flask -->|boto3.get_secret_value| SecretsManager
    CWAgent -->|PutMetricData & PutLogEvents| CloudWatch
    IAM -.->|Assumed by EC2| EC2
```

---

## 2. Application Tier Architecture

Vector Image: [application_architecture.svg](file:///c:/Users/sriram/OneDrive/Desktop/cloud/documentation/final-report/architecture_diagrams/application_architecture.svg)

```mermaid
sequenceDiagram
    autonumber
    actor User as Web Browser (User)
    participant Nginx as Nginx (Reverse Proxy :80)
    participant Gunicorn as Gunicorn WSGI (:8000)
    participant Flask as Flask Application (Python 3.12)
    participant IAM as EC2 IAM Instance Profile
    participant RDS as Amazon RDS (MySQL 8.0)
    participant S3 as Amazon S3 Storage Bucket

    User->>Nginx: HTTP Request (GET / POST)
    Nginx->>Gunicorn: Forward to WSGI socket (127.0.0.1:8000)
    Gunicorn->>Flask: Dispatch request to Worker process
    alt Relational Data Query
        Flask->>RDS: SQL Query via SQLAlchemy / PyMySQL Connection Pool
        RDS-->>Flask: Result Set
    else Assignment File Upload
        Flask->>IAM: Retrieve Temporary Security Credentials
        IAM-->>Flask: AWS STS Credentials
        Flask->>S3: Stream binary file via Boto3 upload_fileobj()
        S3-->>Flask: S3 Object Key Confirmation
        Flask->>RDS: Store S3 Key in assignments / submissions table
    else Assignment File Download
        Flask->>S3: Retrieve stream via Boto3 get_object()
        S3-->>Flask: Streaming Body (io.BytesIO)
        Flask-->>Gunicorn: Binary stream with MIME-type headers
    end
    Flask-->>Gunicorn: HTML Template / JSON Response
    Gunicorn-->>Nginx: HTTP Response
    Nginx-->>User: Rendered Web Page / Download Response
```

---

## 3. Amazon S3 Storage Architecture

Vector Image: [s3_storage_architecture.svg](file:///c:/Users/sriram/OneDrive/Desktop/cloud/documentation/final-report/architecture_diagrams/s3_storage_architecture.svg)

```mermaid
flowchart LR
    subgraph Client["Client Uploads"]
        FacultyUpload["Faculty Assignment Brief<br/>(.pdf, .docx, .txt)"]
        StudentUpload["Student Solution Zip<br/>(.zip, .tar.gz)"]
    end

    subgraph App["Flask Application (EC2)"]
        UploadHandler["save_uploaded_file()"]
        DownloadHandler["retrieve_file_stream()"]
        IAMAuth["IAM Instance Profile Auth<br/>(No Hardcoded API Keys)"]
    end

    subgraph S3["Amazon S3 Private Bucket"]
        BucketConfig["Bucket: student-academic-mgmt-dev-storage-924084838125<br/>• 100% Block Public Access<br/>• SSE-AES256 Server-Side Encryption<br/>• Object Versioning Enabled"]
        AssignPrefix["assignments/<br/>(Instruction Brief Files)"]
        SubPrefix["submissions/<br/>(Student Submission Files)"]
    end

    subgraph Fallback["Development / Local Mode"]
        LocalDisk["uploads/ local disk mirror"]
    end

    FacultyUpload --> UploadHandler
    StudentUpload --> UploadHandler
    UploadHandler -->|Production Mode (USE_S3=True)| S3
    UploadHandler -->|Development Mode (USE_S3=False)| LocalDisk
    DownloadHandler -->|Stream io.BytesIO| S3
    DownloadHandler -.->|Fallback if S3 offline| LocalDisk
```

---

## 4. Terraform IaC Provisioning Workflow

Vector Image: [terraform_workflow.svg](file:///c:/Users/sriram/OneDrive/Desktop/cloud/documentation/final-report/architecture_diagrams/terraform_workflow.svg)

```mermaid
flowchart TD
    subgraph Code["Declarative Infrastructure Code"]
        main["main.tf (VPC, Subnets, EC2, RDS, S3, IAM)"]
        monitoring["monitoring.tf (Dashboard, 5 Alarms, Log Groups)"]
        variables["variables.tf & terraform.tfvars"]
        outputs["outputs.tf"]
    end

    subgraph PlanPhase["Planning & Verification"]
        tf_plan["terraform plan -out=tfplan"]
        diff_check["Calculates Resource Diff<br/>Guarantees 0 Destroy / 0 Replacement"]
    end

    subgraph ApplyPhase["Automated Deployment"]
        tf_apply["terraform apply tfplan"]
        aws_api["AWS Provider (ap-south-1 APIs)"]
    end

    subgraph Target["Live AWS Managed Infrastructure"]
        VPC_Res["Networking (VPC, Subnets, Route Tables, IGW)"]
        Compute_Res["Compute & Database (EC2 t3.micro, RDS MySQL 8.0)"]
        Storage_Res["Storage & Auth (S3 Bucket, IAM Role, Secrets Manager)"]
        Monitor_Res["Monitoring (CloudWatch Dashboard, 5 Alarms, Logs)"]
    end

    Code --> tf_plan
    tf_plan --> diff_check
    diff_check --> tf_apply
    tf_apply --> aws_api
    aws_api --> Target
```
