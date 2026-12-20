# Flow

**Your desktop, powered by AI.**

Flow is an experimental Windows desktop AI assistant built with Python and PySide6. It uses a large language model to understand natural-language requests and perform supported desktop actions.

## Features

- Natural-language AI interaction
- Open and focus desktop applications
- Open URLs and perform Google searches
- Search the web and read webpages
- Search for YouTube videos
- Type text and perform keyboard actions
- Mouse clicks, scrolling and hotkeys
- List open windows and capture screenshots
- Groq API integration

## Tech Stack

- Python
- PySide6
- Groq API
- PyAutoGUI
- Windows API (`pywin32`)
- Vosk speech recognition
- MSS and Pillow

## Project Structure

```text
Flow/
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
├── skydive_icon.ico
├── requirements.txt
└── .gitignore
```

## Setup

1. Install Python 3.10 or newer.
2. Clone this repository.
3. Install dependencies:

```cmd
pip install -r requirements.txt
```

4. Create a `.env` file in the project root and configure your API key:

```env
GROQ_API_KEY=your_groq_api_key
GROQ_MODEL=openai/gpt-oss-20b
```

5. Run Flow:

```cmd
python main.py
```

## Notes

- Windows is the target operating system.
- API credentials must be kept private.
- The Vosk speech-recognition model may need to be downloaded separately if voice recognition is enabled.

## License

This project is licensed under the MIT License.
