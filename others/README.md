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
- Windows API (pywin32)
- Whisper (faster-whisper) and NumPy
- MSS and Pillow

## Requirements

- Windows 10 or newer
- Python 3.10 or newer
- A Groq API key

## Installation

Clone the repository:

```cmd
git clone https://github.com/charantejamacherla-jpg/Flow.git
cd Flow
```

Create and activate a virtual environment:

```cmd
python -m venv .venv
.venv\Scripts\activate
```

Install dependencies:

```cmd
python -m pip install -r others\requirements.txt
```

## Configuration

Create your environment file:

```cmd
copy others\config\.env.example .env
```

Open `.env` and add your own Groq API key:

```env
GROQ_API_KEY=your_groq_api_key
GROQ_MODEL=openai/gpt-oss-20b
```

Never share or commit your `.env` file.

## Run

```cmd
python -m backend.main
```

## Security

- Keep API keys private.
- Never commit `.env` files.
- Review desktop actions before allowing them to affect important work.

## Contributing

Contributions are welcome! Read [CONTRIBUTING.md](docs/CONTRIBUTING.md) before submitting a pull request.

## License

MIT License. See [LICENSE](LICENSE).
