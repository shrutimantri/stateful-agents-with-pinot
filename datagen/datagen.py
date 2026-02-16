import csv
import time
import os
import json
from datetime import datetime
import subprocess
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Pinot settings
PINOT_URL = os.getenv("PINOT_URL")  # e.g. "http://localhost:9000/ingest" or Controller URL
BATCH_SIZE = int(os.getenv("BATCH_SIZE", "100"))

CSV_FILE_PATH = os.path.join(os.path.dirname(__file__), "transaction_data.csv")

class PinotClient:
    def __init__(self, output_file):
        self.output_file = output_file
        self.all_data = []

    def insert_batch(self, batch_data):
        if not batch_data:
            return
        self.all_data.extend(batch_data)
        print(f"Accumulated {len(batch_data)} records. Total: {len(self.all_data)}")

    def flush_to_file(self):
        print(f"Writing {len(self.all_data)} records to {self.output_file}...")
        with open(self.output_file, 'w') as f:
            json.dump(self.all_data, f, indent=2)
        print("Done writing JSON file.")

def process_row(row):
    """
    Convert CSV row values to appropriate types for JSON.
    Expected headers: userId, transactionId, transactionTime, itemCode, itemDescription, numberOfItemsPurchased, costPerItem, country
    """
    try:
        if "transactionId" in row:
            row["transactionId"] = int(row["transactionId"])

        if "userId" in row and row["userId"].isdigit():
            row["userId"] = int(row["userId"])

        # "itemCode" might be alphanumeric? Sample "465549".
        if "itemCode" in row and row["itemCode"].isdigit():
            row["itemCode"] = int(row["itemCode"])
            
        # Parse "Sat Feb 02 12:50:00 IST 2019" to timestamp
        if "transactionTime" in row:
            try:
                dt_str = row['transactionTime'].replace('IST', '+0530')
                dt = datetime.strptime(dt_str, '%a %b %d %H:%M:%S %z %Y')
                row['transactionTime'] = int(dt.timestamp() * 1000) # Milliseconds
            except Exception as e:
                print(f"Error parsing date {row.get('transactionTime')}: {e}")
                # Fallback or keep as is? If schema expects LONG, we must convert or fail.
                # Let's set to 0 or current time if fail, but better to log.
                row['transactionTime'] = 0

        return row
    except ValueError as e:
        print(f"Skipping row due to type conversion error: {e} | Row: {row}")
        return None

def main():
    print("Starting Datagen for Pinot (CSV -> JSON)...")
    
    output_file = "transaction_data.json"
    client = PinotClient(output_file)
    current_batch = []
    total_records = 0

    if not os.path.exists(CSV_FILE_PATH):
        print(f"Error: CSV file not found at {CSV_FILE_PATH}")
        return

    try:
        with open(CSV_FILE_PATH, mode='r', encoding='utf-8-sig') as csvfile:
            # encoding='utf-8-sig' handles BOM if present
            reader = csv.DictReader(csvfile)
            
            for row in reader:
                processed_row = process_row(row)
                if processed_row:
                    current_batch.append(processed_row)

                if len(current_batch) >= BATCH_SIZE:
                    client.insert_batch(current_batch)
                    total_records += len(current_batch)
                    current_batch = []

            # Flush remaining
            if current_batch:
                client.insert_batch(current_batch)
                total_records += len(current_batch)
                current_batch = []

        client.flush_to_file()
        print(f"Finished processing CSV. Total records processed: {total_records}")

        # Ingest data into Pinot
        print("Ingesting data into Pinot...")
        import subprocess
        
        # Locate pinot-admin.sh - assuming it's in the PATH or we know where it is.
        # For this environment, we know the path.
        PINOT_ADMIN_PATH = "/Users/shrutimantri/Downloads/apache-pinot-1.4.0-bin/bin/pinot-admin.sh"
        
        if not os.path.exists(PINOT_ADMIN_PATH):
             print(f"Warning: pinot-admin.sh not found at {PINOT_ADMIN_PATH}. Skipping ingestion.")
             return

        cmd = [
            PINOT_ADMIN_PATH, "ImportData",
            "-dataFilePath", output_file,
            "-format", "JSON",
            "-table", "transaction",
            "-controllerURI", PINOT_URL or "http://localhost:9000"
        ]
        
        try:
            subprocess.run(cmd, check=True)
            print("Successfully ingested data into Pinot.")
        except subprocess.CalledProcessError as e:
            print(f"Error during ingestion: {e}")

    except KeyboardInterrupt:
        print("Stopped by user.")
    except Exception as e:
        print(f"Unexpected error: {e}")

if __name__ == "__main__":
    main()
