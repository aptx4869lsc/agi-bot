import os, subprocess, sys
print("hello from kaggle", sys.version.split()[0])
print("cwd:", os.getcwd())
for cmd in (["nvidia-smi", "-L"], ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"]):
    try:
        print(subprocess.run(cmd, capture_output=True, text=True).stdout.strip())
    except Exception as e:
        print("ERR", e)
