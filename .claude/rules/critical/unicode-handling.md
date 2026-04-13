# CRITICAL: Windows Unicode Handling

**NEVER use emojis or Unicode characters in code** - Windows console encoding (cp1252) cannot handle them.

## The Problem

Windows console uses cp1252 encoding by default, which cannot handle Unicode characters like emojis. This causes:
- UnicodeEncodeError crashes
- Corrupted output
- Failed script executions

## When Printing Data

```python
# WRONG - Will fail on Windows with emojis
print(f"Content: {data}")

# RIGHT - Handle encoding errors gracefully
print(f"Content: {data}".encode('ascii', errors='replace').decode('ascii'))

# OR strip Unicode before printing
import re
clean_data = re.sub(r'[^\x00-\x7F]+', '', data)
print(f"Content: {clean_data}")
```

## File Operations

Always use UTF-8 encoding for file operations:

```python
# Reading files
with open(file_path, 'r', encoding='utf-8') as f:
    content = f.read()

# Writing files
with open(file_path, 'w', encoding='utf-8') as f:
    f.write(content)
```

## Never Use Emojis In

- Code (function names, variables, comments)
- Log messages
- Error messages
- Print statements
- Status output strings
