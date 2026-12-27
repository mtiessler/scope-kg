import os
import pandas as pd

def inspect_headers():
    folder_path = os.getcwd()
    print(f"\n[INFO] Scanning folder: {folder_path}\n")

    results = []

    for file_name in sorted(os.listdir(folder_path)):
        if not file_name.endswith(".csv"):
            continue

        try:
            # read just the header + first row
            df = pd.read_csv(file_name, nrows=1)
            headers = list(df.columns)
            sample = df.iloc[0].to_dict() if not df.empty else {}

            print(f"{file_name}")
            print(f"Columns ({len(headers)}): {headers}")
            print(f"Sample row: {sample}\n")

            results.append({
                "file": file_name,
                "columns": headers,
                "sample": sample
            })
        except Exception as e:
            print(f"[ERROR] Could not read {file_name}: {e}\n")

    return results


if __name__ == "__main__":
    data_summary = inspect_headers()
    log_path = os.path.join(os.getcwd(), "headers_log.txt")
    with open(log_path, "w", encoding="utf-8") as f:
        for entry in data_summary:
            f.write(f"{entry['file']}\n")
            f.write(f"Columns ({len(entry['columns'])}): {entry['columns']}\n")
            f.write(f"Sample row: {entry['sample']}\n\n")

    print(f"[INFO] Summary saved to {log_path}")
