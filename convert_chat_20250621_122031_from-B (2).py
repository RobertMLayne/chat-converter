import os
import json
from bs4 import BeautifulSoup
from markdownify import markdownify as md
from pathlib import Path

# Configure directories
input_file = "C:/dev/projects/content_extractor/chat.html"
output_dir = Path("C:/dev/projects/content_extractor/output")
output_dir.mkdir(parents=True, exist_ok=True)

# Read HTML content
with open(input_file, "r", encoding="utf-8") as file:
    html_content = file.read()

# Parse HTML with BeautifulSoup
soup = BeautifulSoup(html_content, "html.parser")

# Function to split chats logically (modify based on HTML structure)
def split_chats(soup):
    # Adjust based on your HTML chat structure
    chats = soup.find_all(class_="chat")
    if not chats:
        # Fallback: split by h1/h2 or similar headers if no 'chat' class
        chats = soup.find_all(['h1', 'h2'])
    return chats

chats = split_chats(soup)

# Ensure chats are properly segmented
chat_contents = []
for i, chat in enumerate(chats):
    chat_text = ""
    next_node = chat.find_next_sibling()
    while next_node and next_node.name not in ['h1', 'h2', 'div', 'section']:
        chat_text += str(next_node)
        next_node = next_node.find_next_sibling()
    chat_contents.append({
        "title": chat.get_text(strip=True),
        "html": chat_text.strip()
    })

# Generate files per chat
for idx, chat in enumerate(chat_contents, start=1):
    safe_title = f"chat_{idx}_{chat['title'][:30].replace(' ', '_').replace('/', '_')}"
    
    # Markdown conversion
    markdown_content = md(chat['html'], heading_style="ATX")
    md_path = output_dir / f"{safe_title}.md"
    with open(md_path, "w", encoding="utf-8") as md_file:
        md_file.write(f"# {chat['title']}\n\n{markdown_content}")

    # JSON conversion
    json_path = output_dir / f"{safe_title}.json"
    with open(json_path, "w", encoding="utf-8") as json_file:
        json.dump({"title": chat["title"], "content": markdown_content}, json_file, indent=2)

    # TXT conversion (plain text extraction)
    plain_text = BeautifulSoup(chat['html'], "html.parser").get_text(separator="\n", strip=True)
    txt_path = output_dir / f"{safe_title}.txt"
    with open(txt_path, "w", encoding="utf-8") as txt_file:
        txt_file.write(f"{chat['title']}\n\n{plain_text}")

    print(f"✅ Processed: {chat['title']}")

print("🎯 All conversions completed successfully.")
