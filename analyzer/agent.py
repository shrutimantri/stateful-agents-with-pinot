import os
import json
import time
import requests
from google import genai
from google.genai import types
from pinotdb import connect
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

PINOT_HOST = os.getenv("PINOT_HOST", "localhost")
PINOT_BROKER_PORT = int(os.getenv("PINOT_BROKER_PORT", 8000))
PINOT_CONTROLLER_URL = os.getenv("PINOT_URL", "http://localhost:9000")
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY")

if not GOOGLE_API_KEY:
    print("Error: GOOGLE_API_KEY not found in environment variables.")
    exit(1)

client = genai.Client(api_key=GOOGLE_API_KEY)

def query_pinot(sql: str):
    """Executes a SQL query against Pinot."""
    try:
        conn = connect(host=PINOT_HOST, port=PINOT_BROKER_PORT, path='/query/sql', scheme='http')
        curs = conn.cursor()
        curs.execute(sql)
        return [row for row in curs]
    except Exception as e:
        return f"Error executing query: {e}"

def get_memory(session_id: str):
    """Retrieves the last 20 messages for a given session."""
    # Try reading from local file first (Read-your-writes consistency for standard Agent)
    # Since we are using an Offline table, queries might lag behind ingestion if we rely only on Pinot
    # for immediate context.
    memory_file = "analyzer_memory.json"
    if os.path.exists(memory_file):
        try:
            with open(memory_file, 'r') as f:
                data = json.load(f)
                # Filter by session_id and sort
                session_data = [x for x in data if x.get("session_id") == session_id]
                session_data.sort(key=lambda x: x["ts"], reverse=True)
                return [[x["role"], x["content"]] for x in session_data[:20]][::-1]
        except Exception as e:
            print(f"Error reading memory file: {e}")
            
    # Fallback to Pinot Query if file doesn't exist
    sql = f"SELECT role, content FROM memory WHERE session_id = '{session_id}' ORDER BY ts DESC LIMIT 20"
    results = query_pinot(sql)
    if isinstance(results, list):
        return results[::-1] 
    return []

def save_memory(session_id: str, role: str, content: str):
    """Saves a message to the memory table in Pinot."""
    ts = int(time.time() * 1000)
    data = [{
        "session_id": session_id,
        "role": role,
        "content": content,
        "ts": ts
    }]
    
    # 1. Persist to local JSON file for functional agent memory (Immediate Consistency)
    memory_file = "analyzer_memory.json"
    existing_memory = []
    if os.path.exists(memory_file):
        try:
            with open(memory_file, 'r') as f:
                existing_memory = json.load(f)
        except:
            pass
    
    existing_memory.append(data[0])
    try:
        with open(memory_file, 'w') as f:
            json.dump(existing_memory, f, indent=2)
        print(f"Saved to {memory_file}")
    except Exception as e:
        print(f"Failed to write to {memory_file}: {e}")

    # 2. Ingest into Pinot using Controller API (ingestFromFile)
    try:
        # Create a temp file for the record
        tmp_file = f"memory_{ts}.json"
        with open(tmp_file, 'w') as f:
            json.dump(data, f)
            
        import urllib.parse
        # Construct parameters for ingestFromFile
        # We need to specify the table and the input format (JSON)
        # The recordReader.className is optional if inputFormat is standard, but good to be explicit
        batch_config = {
            "inputFormat": "json",
            "recordReader.className": "org.apache.pinot.spi.data.readers.JSONRecordReader"
        }
        params_map = {
            "tableNameWithType": "memory_OFFLINE",
            "batchConfigMapStr": json.dumps(batch_config)
        }
        query_str = urllib.parse.urlencode(params_map)
        url = f"{PINOT_CONTROLLER_URL}/ingestFromFile?{query_str}"
        
        with open(tmp_file, 'rb') as f:
            files = {'file': (tmp_file, f, 'application/json')}
            response = requests.post(url, files=files)
            
            if response.status_code == 200:
                print("Successfully ingested into Pinot via Controller.")
            else:
                print(f"Ingestion failed: {response.status_code} {response.text}")

    except Exception as e:
        print(f"Pinot Ingestion Failed (Non-blocking): {e}")
    finally:
        # Cleanup
        if os.path.exists(tmp_file):
            os.remove(tmp_file)

def run_agent(session_id: str, user_query: str):
    # 1. Get History
    history_rows = get_memory(session_id)
    history_context = "\n".join([f"{r[0]}: {r[1]}" for r in history_rows])
    
    # 2. Get Transaction Context (Last 10 transactions)
    tools = [query_pinot]
    
    # 3. Construct Prompt
    print(f"Agent Configured for Session: {session_id}")
    
    # Save User Query to Memory
    save_memory(session_id, "user", user_query)

    response = client.models.generate_content(
        model='gemini-2.0-flash', # Corrected model
        contents=f"Context from previous conversation:\n{history_context}\n\nUser Query: {user_query}\n\nYou have access to a tool `query_pinot` to query the `transaction` table. Schema: transactionId, userId, transactionTime (LONG epoch), itemCode, itemDescription, numberOfItemsPurchased, costPerItem, country.",
        config=types.GenerateContentConfig(
            tools=[query_pinot],
            system_instruction="You are a transaction analyzer agent. You can query the 'transaction' table in Pinot. When asked about transactions, query the table. Provide concise answers."
        )
    )
    
    # Handle Tool Calls
    final_response = "I couldn't process that."
    
    # Simple tool execution loop (simplified for demo)
    if response.candidates and response.candidates[0].content.parts:
        for part in response.candidates[0].content.parts:
            if part.function_call:
                fc = part.function_call
                fn_name = fc.name
                fn_args = fc.args
                print(f"Tool Call: {fn_name}({fn_args})")
                
                if fn_name == "query_pinot":
                    sql_res = query_pinot(fn_args["sql"])
                    print(f"Tool Result: {sql_res}")
                    
                    # Generate final response with tool output
                    res2 = client.models.generate_content(
                        model='gemini-2.0-flash', # Corrected model
                        contents=[
                            types.Content(role="user", parts=[types.Part(text=f"Context: {history_context}\nUser: {user_query}")]),
                            types.Content(role="model", parts=[part]),
                            types.Content(role="user", parts=[types.Part(text=f"Tool Output: {sql_res}")])
                        ]
                    )
                    final_response = res2.text
            elif part.text:
                final_response = part.text

    print(f"Agent: {final_response}")
    
    # Save Model Response to Memory
    save_memory(session_id, "model", final_response)
    return final_response

def main():
    # Sample Use Case
    session_id = "demo_session_1"
    
    print("\n--- Query 1 ---")
    q1 = "List the last 10 transactions for the userId 324429"
    run_agent(session_id, q1)
    
    print("\n--- Query 2 ---")
    q2 = "can you just tell me the details of the second last order?"
    run_agent(session_id, q2)

if __name__ == "__main__":
    main()
