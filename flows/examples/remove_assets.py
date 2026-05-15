import os
import json

# Get the current directory
current_folder = os.getcwd()

# Iterate over all files in the current folder
for filename in os.listdir(current_folder):
    if filename.endswith(".json"):
        file_path = os.path.join(current_folder, filename)

        # Read and modify the JSON content
        with open(file_path, 'r', encoding='utf-8') as file:
            try:
                data = json.load(file)
                # Remove the specified keys
                data.pop("assetStorage", None)
                data.pop("assets", None)
            except json.JSONDecodeError:
                print(f"Error decoding JSON in {filename}, skipping.")
                continue

        # Write the modified JSON back to the file
        with open(file_path, 'w', encoding='utf-8') as file:
            json.dump(data, file, indent=2)

print("Processing complete.")