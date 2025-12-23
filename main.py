"""
Teradata Auto Upload Script
Automatically uploads CSV files to Teradata, creating tables as needed
"""

import os
import sys
import csv
import shutil
from datetime import datetime
import teradatasql
import pandas as pd
from db_config import db

TERADATA_HOST = db.get_host()  # configure in db_config.py
TERADATA_USER = db.get_username() 
TERADATA_PASSWORD = db.get_password() 

AUTO_FOLDER = r"c:\Users\ekoester\Auto"  # file path to the automated folder with list of database folders

BATCH_SIZE = 1000  # Number of rows to insert at once
FASTLOAD_THRESHOLD = 250000  # Use FastLoad for files with more than this many rows
FASTLOAD_ENABLED = True  # Set to False to disable 



def clean_table_name(name: str) -> str:
    """Clean a table name by replacing special characters"""
    return name.replace(' ', '_').replace('-', '_')


class ColumnDefinition:
    """Encapsulates column name, cleaned name, and detected Teradata type"""
    
    def __init__(self, original_name: str, series: pd.Series = None):
        self.original_name = original_name
        self.cleaned_name = self._clean_name(original_name)
        self.teradata_type = self._detect_type(series) if series is not None else "VARCHAR(255)"
    
    @staticmethod
    def _clean_name(name: str) -> str:
        """Clean a column name by replacing special characters"""
        return name.replace(' ', '_').replace('-', '_')
    
    def _detect_type(self, series: pd.Series) -> str:
        """Detect the appropriate Teradata data type for a pandas Series"""
        series_clean = series.dropna()
        
        if len(series_clean) == 0:
            return "VARCHAR(255)"
        
        # FIRST: Try to detect numeric types (decimals only - no integer types for SAS studio)
        try:
            numeric_series = pd.to_numeric(series_clean, errors='raise')
            
            if (numeric_series % 1 == 0).all():
                # Integer values -> DECIMAL with scale 0
                max_abs = max(abs(numeric_series.max()), abs(numeric_series.min()))
                if max_abs == 0:
                    precision = 1
                else:
                    precision = len(str(int(max_abs)))
                # Add buffer and constrain to valid range
                precision = min(max(precision + 2, 5), 38)
                return f"DECIMAL({precision},0)"
            else:
                # Decimal values -> DECIMAL with appropriate scale
                str_values = series_clean.astype(str)
                
                max_total_digits = 0
                max_decimal_places = 0
                
                for val_str in str_values:
                    val_str = val_str.replace('-', '')
                    
                    if '.' in val_str:
                        parts = val_str.split('.')
                        integer_part = parts[0]
                        decimal_part = parts[1]
                        total_digits = len(integer_part) + len(decimal_part)
                        decimal_places = len(decimal_part)
                    else:
                        total_digits = len(val_str)
                        decimal_places = 0
                    
                    max_total_digits = max(max_total_digits, total_digits)
                    max_decimal_places = max(max_decimal_places, decimal_places)
                
                precision = min(max_total_digits + 2, 38)
                scale = min(max_decimal_places, precision - 1)
                precision = max(precision, 10)
                scale = max(scale, 2)
                
                return f"DECIMAL({precision},{scale})"
        except:
            pass
        
        # SECOND: Try to detect dates and timestamps using REGEX
        try:
            str_series = series_clean.astype(str)
            
            timestamp_pattern = r'^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}(\.\d+)?$'
            if str_series.str.match(timestamp_pattern).all():
                pd.to_datetime(series_clean, errors='raise')
                return "TIMESTAMP"
            
            date_pattern = r'^\d{4}-\d{2}-\d{2}$'
            if str_series.str.match(date_pattern).all():
                pd.to_datetime(series_clean, format='%Y-%m-%d', errors='raise')
                return "DATE"
        except:
            pass
        
        # DEFAULT: VARCHAR with appropriate size
        max_length = series_clean.astype(str).str.len().max()
        varchar_size = min(max(max_length + 50, 50), 1000)
        return f"VARCHAR({varchar_size})"
    
    def sql_definition(self) -> str:
        """Return SQL column definition: "column_name" TYPE"""
        return f'"{self.cleaned_name}" {self.teradata_type}'
    
    def sql_quoted_name(self) -> str:
        """Return quoted column name for SQL"""
        return f'"{self.cleaned_name}"'
    
    def fastload_define(self) -> str:
        """Return FastLoad DEFINE field"""
        return f'      {self.cleaned_name} (VARCHAR(1000))'
    
    def fastload_insert(self) -> str:
        """Return FastLoad INSERT field with FORMAT if needed"""
        if 'TIMESTAMP' in self.teradata_type:
            return f":{self.cleaned_name}(FORMAT 'YYYY-MM-DD HH:MI:SS.S')"
        elif 'DATE' in self.teradata_type:
            return f":{self.cleaned_name}(FORMAT 'YYYY-MM-DD')"
        else:
            return f":{self.cleaned_name}"


class TeradataUploader:
    def __init__(self, host, user, password):
        self.host = host
        self.user = user
        self.password = password
        self.connection = None
        self.current_log_file = None
        
    def setup_database_folders(self, database_path, database_name):
        """
        Create log and completed folders inside the database directory
        Returns: (log_folder, completed_folder, log_file)
        """
        log_folder = os.path.join(database_path, "log")
        completed_folder = os.path.join(database_path, "completed")
        
        os.makedirs(log_folder, exist_ok=True)
        os.makedirs(completed_folder, exist_ok=True)
        
        log_filename = f"upload_log_{database_name}_{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.txt"
        log_file = os.path.join(log_folder, log_filename)
        
        return log_folder, completed_folder, log_file
    
    def log(self, message, level="INFO"):
        """Write message to log file and print to console"""
        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        log_message = f"[{timestamp}] [{level}] {message}"
        print(log_message)
        
        if self.current_log_file:
            with open(self.current_log_file, 'a', encoding='utf-8') as f:
                f.write(log_message + '\n')
    
    def connect(self):
        """Establish connection to Teradata"""
        try:
            self.log("Connecting to Teradata...")
            self.connection = teradatasql.connect(
                host=self.host,
                user=self.user,
                password=self.password
            )
            self.log("Successfully connected to Teradata")
            return True
        except Exception as e:
            self.log(f"Failed to connect to Teradata: {str(e)}", "ERROR")
            return False
    
    def disconnect(self):
        """Close Teradata connection"""
        if self.connection:
            self.connection.close()
            self.log("Disconnected from Teradata")
    
    def build_column_definitions(self, df: pd.DataFrame) -> list:
        """
        Build ColumnDefinition objects for all columns in a DataFrame
        Returns: List of ColumnDefinition objects
        """
        columns = []
        for col_name in df.columns:
            col_def = ColumnDefinition(col_name, df[col_name])
            columns.append(col_def)
            self.log(f"  Column: {col_def.cleaned_name} -> {col_def.teradata_type}")
        return columns
    
    def create_table(self, database_name, table_name, df):
        """
        Create a Teradata table based on DataFrame structure
        Stops immediately if any error occurs
        """
        cursor = self.connection.cursor()
        
        try:
            columns = self.build_column_definitions(df)
            column_defs_sql = ', '.join([col.sql_definition() for col in columns])
            
            create_sql = f"""
            CREATE TABLE {database_name}.{table_name} (
                {column_defs_sql}
            )
            """
            
            self.log(f"Creating table: {database_name}.{table_name}")
            cursor.execute(create_sql)
            self.log(f"Successfully created table {database_name}.{table_name}")
            cursor.close()
            return True
            
        except Exception as e:
            self.log(f"Error creating table {database_name}.{table_name}: {str(e)}", "ERROR")
            cursor.close()
            raise
    
    def insert_data(self, database_name, table_name, df):
        """
        Insert data from DataFrame into Teradata table using batch insertion
        Stops immediately if any error occurs during insertion
        """
        cursor = self.connection.cursor()
        
        try:
            # Build column definitions and apply cleaned names to DataFrame
            columns = [ColumnDefinition(col) for col in df.columns]
            df.columns = [col.cleaned_name for col in columns]
            
            # Build INSERT statement
            column_names = ', '.join([col.sql_quoted_name() for col in columns])
            placeholders = ', '.join(['?' for _ in columns])
            insert_sql = f"INSERT INTO {database_name}.{table_name} ({column_names}) VALUES ({placeholders})"
            
            self.log(f"Inserting {len(df)} rows into {database_name}.{table_name} (using batch insertion)")
            
            # Convert DataFrame to list of tuples for batch insertion
            data_rows = []
            for idx, row in df.iterrows():
                values = tuple([None if pd.isna(val) else val for val in row])
                data_rows.append(values)
            
            # Process in batches
            batch_size = BATCH_SIZE
            total_rows = len(data_rows)
            rows_inserted = 0
            
            for i in range(0, total_rows, batch_size):
                batch = data_rows[i:i + batch_size]
                try:
                    cursor.executemany(insert_sql, batch)
                    rows_inserted += len(batch)
                    
                    if total_rows > 5000:
                        self.log(f"  Progress: {rows_inserted}/{total_rows} rows inserted ({rows_inserted*100//total_rows}%)")
                        
                except Exception as e:
                    self.log(f"Batch insertion failed at rows {i+1} to {i+len(batch)}", "ERROR")
                    self.log(f"Error: {str(e)}", "ERROR")
                    self.log("Attempting to identify problematic row...", "ERROR")
                    
                    for j, row_data in enumerate(batch):
                        try:
                            cursor.execute(insert_sql, row_data)
                        except Exception as row_error:
                            actual_row_num = i + j + 1
                            self.log(f"ERROR inserting row {actual_row_num}: {str(row_error)}", "ERROR")
                            self.log(f"Row data: {dict(zip(df.columns, row_data))}", "ERROR")
                            cursor.close()
                            raise Exception(f"Failed to insert row {actual_row_num}: {str(row_error)}")
                    
                    cursor.close()
                    raise
            
            self.connection.commit()
            self.log(f"Successfully inserted {rows_inserted} rows into {database_name}.{table_name}")
            cursor.close()
            return True
            
        except Exception as e:
            self.connection.rollback()
            self.log(f"Error inserting data into {database_name}.{table_name}: {str(e)}", "ERROR")
            cursor.close()
            raise
    
    def insert_data_fastload(self, database_name, table_name, df, csv_path):
        """
        Insert data using Teradata FastLoad for large files
        """
        import tempfile
        
        self.log(f"Using FastLoad for {len(df)} rows into {database_name}.{table_name}")
        
        try:
            # Build column definitions
            columns = self.build_column_definitions(df)
            df.columns = [col.cleaned_name for col in columns]
            
            # Create temporary directory for FastLoad files
            temp_dir = tempfile.mkdtemp()
            
            fastload_script_path = os.path.join(temp_dir, f"fastload_{table_name}.fl")
            data_file_path = os.path.join(temp_dir, f"data_{table_name}.txt")
            log_file_path = os.path.join(temp_dir, f"fastload_{table_name}.log")
            error_table_1 = f"{table_name}_ERR1"
            error_table_2 = f"{table_name}_ERR2"
            
            # Export DataFrame to pipe-delimited file
            self.log(f"Preparing data file for FastLoad...")
            df.to_csv(data_file_path, 
                    sep='|', 
                    index=False, 
                    header=False, 
                    na_rep='', 
                    encoding='utf-8',
                    date_format='%Y-%m-%d %H:%M:%S',
                    chunksize=50000)
            
            # Build FastLoad script components using ColumnDefinition methods
            column_defs_str = ',\n      '.join([col.sql_definition() for col in columns])
            define_fields_str = ',\n'.join([col.fastload_define() for col in columns])
            insert_fields_str = ','.join([col.fastload_insert() for col in columns])
            
            fastload_script = f"""
    .SESSIONS 288;
    .LOGON {TERADATA_HOST}/{TERADATA_USER},{TERADATA_PASSWORD};
    DROP TABLE {database_name}.{table_name};
    DROP TABLE {database_name}.{error_table_1};
    DROP TABLE {database_name}.{error_table_2};
    CREATE MULTISET TABLE {database_name}.{table_name}, FALLBACK,
        NO BEFORE JOURNAL,
        NO AFTER JOURNAL,
        CHECKSUM = DEFAULT,
        DEFAULT MERGEBLOCKRATIO
        (
        {column_defs_str})
    NO PRIMARY INDEX;
    begin loading {database_name}.{table_name}
    errorfiles {database_name}.{error_table_1},
    {database_name}.{error_table_2}
    CHECKPOINT 100000;
    RECORD 2 THRU 100000000;
    SET RECORD VARTEXT "|" NOSTOP;
    DEFINE
    {define_fields_str}
    file="{data_file_path}";
    insert into {database_name}.{table_name}({insert_fields_str});
    end loading;
    logoff;
    """
            
            with open(fastload_script_path, 'w', encoding='utf-8') as f:
                f.write(fastload_script)
            
            self.log(f"FastLoad script created: {fastload_script_path}")
            self.log(f"Data file created: {data_file_path}")
            
            # Execute FastLoad
            self.log("Executing FastLoad... This may take a few minutes for large files.")
            
            fastload_cmd = f'fastload < "{fastload_script_path}" > "{log_file_path}"'
            os.system(fastload_cmd)
            
            self.log("FastLoad completed")
            
            # Copy FastLoad log to database log folder for reference
            if os.path.exists(log_file_path):
                final_log_path = os.path.join(os.path.dirname(csv_path), "log", f"fastload_{table_name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log")
                shutil.copy(log_file_path, final_log_path)
                self.log(f"FastLoad log saved to: {final_log_path}")
            
            # Clean up error tables
            try:
                cursor = self.connection.cursor()
                cursor.execute(f"DROP TABLE {database_name}.{error_table_1}")
                cursor.execute(f"DROP TABLE {database_name}.{error_table_2}")
                cursor.close()
            except:
                pass
            
            # Clean up temp files
            try:
                os.remove(fastload_script_path)
                os.remove(data_file_path)
                if os.path.exists(log_file_path):
                    os.remove(log_file_path)
                os.rmdir(temp_dir)
            except Exception as e:
                self.log(f"Warning: Could not clean up temp files: {str(e)}", "WARNING")
            
            self.log(f"Successfully loaded {len(df)} rows using FastLoad")
            return True
            
        except Exception as e:
            self.log(f"Error using FastLoad for {database_name}.{table_name}: {str(e)}", "ERROR")
            raise
    
    def process_csv_file(self, csv_path, database_name, table_name):
        """
        Process a single CSV file: create table and upload data
        """
        self.log(f"Processing file: {csv_path}")
        
        df = pd.read_csv(csv_path)
        num_rows = len(df)
        self.log(f"Loaded CSV with {num_rows} rows and {len(df.columns)} columns")
        
        use_fastload = FASTLOAD_ENABLED and num_rows >= FASTLOAD_THRESHOLD
        
        if use_fastload:
            self.log(f"File has {num_rows} rows (>= {FASTLOAD_THRESHOLD}) - Using FastLoad for optimal performance")
            self.insert_data_fastload(database_name, table_name, df, csv_path)
        else:
            self.log(f"File has {num_rows} rows (< {FASTLOAD_THRESHOLD}) - Using batch insertion")
            self.create_table(database_name, table_name, df)
            self.insert_data(database_name, table_name, df)
        
        return True
    
    def move_to_completed(self, csv_path, completed_folder):
        """Move successfully processed file to completed folder"""
        try:
            filename = os.path.basename(csv_path)
            destination = os.path.join(completed_folder, filename)
            shutil.move(csv_path, destination)
            self.log(f"Moved file to: {destination}")
            return True
        except Exception as e:
            self.log(f"Error moving file to completed: {str(e)}", "ERROR")
            return False
    
    def process_all_files(self):
        """Main process: scan all database folders and process CSV files"""
        self.log("=" * 80)
        self.log("Starting Teradata Auto Upload Process")
        self.log("=" * 80)
        
        if not self.connect():
            self.log("Cannot proceed without database connection", "ERROR")
            return
        
        try:
            all_items = os.listdir(AUTO_FOLDER)
            database_folders = [
                folder for folder in all_items
                if os.path.isdir(os.path.join(AUTO_FOLDER, folder))
            ]
            
            self.log(f"Found {len(database_folders)} database folders: {database_folders}")
            
            total_files = 0
            successful_files = 0
            
            for database_name in database_folders:
                database_path = os.path.join(AUTO_FOLDER, database_name)
                
                log_folder, completed_folder, log_file = self.setup_database_folders(database_path, database_name)
                self.current_log_file = log_file
                
                self.log(f"\n{'='*80}")
                self.log(f"Processing database folder: {database_name}")
                self.log(f"Log file: {log_file}")
                self.log(f"Completed folder: {completed_folder}")
                self.log(f"{'='*80}")
                
                all_files = os.listdir(database_path)
                csv_files = [
                    f for f in all_files
                    if os.path.isfile(os.path.join(database_path, f))
                    and f.lower().endswith('.csv')
                ]
                
                skipped_items = [
                    f for f in all_files
                    if f not in csv_files and f not in ['log', 'completed']
                ]
                if skipped_items:
                    self.log(f"Skipping non-CSV items: {skipped_items}")
                
                self.log(f"Found {len(csv_files)} CSV files to process in {database_name}")
                
                if len(csv_files) == 0:
                    self.log(f"No CSV files found in {database_name}, skipping this database")
                    continue
                
                for csv_file in csv_files:
                    total_files += 1
                    csv_path = os.path.join(database_path, csv_file)
                    
                    # Use clean_table_name helper for table names
                    table_name = clean_table_name(os.path.splitext(csv_file)[0])
                    
                    self.log(f"\n--- Processing file {total_files}: {csv_file} -> {database_name}.{table_name} ---")
                    
                    try:
                        self.process_csv_file(csv_path, database_name, table_name)
                        self.move_to_completed(csv_path, completed_folder)
                        successful_files += 1
                        self.log(f"✓ Successfully completed: {csv_file}", "SUCCESS")
                        
                    except Exception as e:
                        self.log(f"✗ FAILED to process: {csv_file}", "ERROR")
                        self.log(f"Error details: {str(e)}", "ERROR")
                        self.log("\n" + "=" * 80)
                        self.log("PROCESS STOPPED DUE TO ERROR")
                        self.log("=" * 80)
                        self.log(f"Database: {database_name}")
                        self.log(f"Files processed before error: {total_files}")
                        self.log(f"Successful: {successful_files}")
                        self.log(f"Failed on: {csv_file}")
                        self.log("=" * 80)
                        raise
            
            self.log("\n" + "=" * 80)
            self.log("PROCESS COMPLETED SUCCESSFULLY")
            self.log("=" * 80)
            self.log(f"Total files processed: {total_files}")
            self.log(f"All {successful_files} files uploaded successfully!")
            self.log("=" * 80)
            
        except Exception as e:
            self.log(f"Critical error in main process: {str(e)}", "ERROR")
        
        finally:
            self.disconnect()


def main():
    """Main entry point"""
    print("Teradata Auto Upload Script")
    print("=" * 80)
    
    uploader = TeradataUploader(TERADATA_HOST, TERADATA_USER, TERADATA_PASSWORD)
    uploader.process_all_files()
    
    print("\nProcess complete. Check log files in each database's log folder.")


if __name__ == "__main__":
    main()
