import requests
import json
import os
import time

PINOT_CONTROLLER_URL = os.getenv("PINOT_URL", "http://localhost:9000")
SCHEMA_FILE = "transaction_schema.json"
TABLE_FILE = "transaction_table.json"
MEMORY_SCHEMA_FILE = "memory_schema.json"
MEMORY_TABLE_FILE = "memory_table.json"

def delete_resources():
    print("Deleting existing table and schema...")
    requests.delete(f"{PINOT_CONTROLLER_URL}/tables/transaction?type=offline")
    requests.delete(f"{PINOT_CONTROLLER_URL}/schemas/transaction")
    requests.delete(f"{PINOT_CONTROLLER_URL}/tables/memory?type=offline")
    requests.delete(f"{PINOT_CONTROLLER_URL}/schemas/memory")
    print("Deleted/Ensured clean state.")
    time.sleep(2)

def create_resource(file_path, url_suffix):
    print(f"Creating resource from {file_path}...")
    if not os.path.exists(file_path):
        print(f"Error: {file_path} not found.")
        return

    with open(file_path, 'r') as f:
        data = json.load(f)
    
    response = requests.post(f"{PINOT_CONTROLLER_URL}/{url_suffix}", json=data)
    
    if response.status_code == 200:
        print(f"Resource from {file_path} created successfully.")
    elif response.status_code == 409:
        print(f"Resource from {file_path} already exists.")
    else:
        print(f"Failed to create resource from {file_path}. Status: {response.status_code}, Response: {response.text}")

def create_schema():
    create_resource(SCHEMA_FILE, "schemas")
    create_resource(MEMORY_SCHEMA_FILE, "schemas")

def create_table():
    create_resource(TABLE_FILE, "tables")
    create_resource(MEMORY_TABLE_FILE, "tables")

def main():
    print(f"Initializing Pinot at {PINOT_CONTROLLER_URL}...")
    # Optional: comment out delete_resources if you want to preserve data, 
    # but for idempotent runs we often delete. 
    # USER NOTE: This wipes 'transaction' data too. 
    # If we want to only create 'memory' without touching 'transaction', we should check existence.
    # For now, let's keep it simple and wipe to ensure cleanliness as per prior instructions.
    delete_resources() 
    create_schema()
    create_table()
    print("Initialization complete.")

if __name__ == "__main__":
    main()
