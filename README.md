# Teradata Auto Upload

Automatically uploads CSV files to Teradata, creating tables with auto-detected column types.

## Overview

This script monitors a designated folder structure where each subfolder represents a Teradata database. CSV files placed in these folders are automatically:

1. Parsed to detect column data types (DECIMAL, DATE, TIMESTAMP, or VARCHAR)
2. Used to create corresponding Teradata tables
3. Uploaded using batch insertion or FastLoad (for large files)
4. Moved to a `completed` subfolder after successful upload

### Folder Structure
```
Auto/
├── DatabaseName1/
│   ├── sales_data.csv      → uploads to DatabaseName1.sales_data
│   ├── customer_list.csv   → uploads to DatabaseName1.customer_list
│   ├── log/                (created automatically)
│   └── completed/          (created automatically)
├── DatabaseName2/
│   └── transactions.csv    → uploads to DatabaseName2.transactions
```

- **Folder name** = Target Teradata database
- **CSV filename** = Target table name (spaces and hyphens become underscores)

## Installation

### Prerequisites

- Python 3.7+
- Teradata database access
- FastLoad utility (optional, for large file optimization)

### Install Dependencies
```bash
pip install teradatasql pandas
```

## Configuration

### 1. Database Credentials

Configure your Teradata connection in `db_config.py`. See the comments in that file for instructions.

### 2. Script Settings

Edit these variables at the top of the script:

| Variable | Default | Description |
|----------|---------|-------------|
| `AUTO_FOLDER` | `c:\Users\ekoester\Auto` | Root folder to scan for database subfolders |
| `BATCH_SIZE` | `1000` | Rows per INSERT batch |
| `FASTLOAD_THRESHOLD` | `250000` | Row count above which FastLoad is used |
| `FASTLOAD_ENABLED` | `True` | Set to `False` to always use batch insertion |

## Usage

1. Create a subfolder in your `AUTO_FOLDER` named after the target Teradata database
2. Place CSV files in that subfolder
3. Run the script:
```bash
python teradata_auto_upload.py
```

### Example

To upload `monthly_sales.csv` to database `SALES_DB`:
```
Auto/
└── SALES_DB/
    └── monthly_sales.csv
```

After running, the script creates table `SALES_DB.monthly_sales` and moves the file:
```
Auto/
└── SALES_DB/
    ├── log/
    │   └── upload_log_SALES_DB_2024-01-15_10-30-00.txt
    └── completed/
        └── monthly_sales.csv
```

### Data Type Detection

The script automatically detects column types based on guidelines for SAS studio (No integers):

| Data Pattern | Teradata Type |
|--------------|---------------|
| Integer values | `DECIMAL(n,0)` |
| Decimal values | `DECIMAL(precision,scale)` |
| `YYYY-MM-DD` | `DATE` |
| `YYYY-MM-DD HH:MM:SS` | `TIMESTAMP` |
| Everything else | `VARCHAR(n)` |

### Logs

Each database folder gets its own `log` subfolder containing timestamped log files with details on table creation, row counts, and any errors encountered.
