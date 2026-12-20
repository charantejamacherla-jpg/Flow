\# Skydive



\*\*Your desktop, powered by AI.\*\*



Skydive is an experimental Windows desktop AI assistant built with Python and PySide6. It uses an LLM to understand natural-language requests and perform supported desktop actions.



\## Features



\- Natural-language AI interaction

\- Open and focus desktop applications

\- Open URLs and perform Google searches

\- Search the web and read webpages

\- Search for YouTube videos

\- Type text and perform keyboard actions

\- Mouse clicks, scrolling and hotkeys

\- List open windows and capture screenshots

\- Groq API integration



\## Tech Stack



\- Python

\- PySide6

\- Groq API

\- PyAutoGUI

\- Windows API (`pywin32`)

\- Vosk speech recognition

\- MSS and Pillow



\## Project Structure



```text

Skydive/

├── core/

│   ├── brain.py

│   ├── desktop.py

│   ├── research.py

│   ├── screen.py

│   ├── tools.py

│   └── voice.py

├── ui/

│   └── window.py

├── main.py

├── skydive\_icon.ico

├── requirements.txt

├── .env.example

└── .gitignore

