# Flow Architecture

Flow is a Windows desktop assistant built with Python and PySide6. The
repository is organized by application responsibility:

```text
backend/main.py            Desktop application entry point
frontend/                  PySide6 interface, taskbar animation and icon
backend/                   Assistant logic, agents, tools and integrations
others/config/             Tracked configuration templates
others/docs/               Architecture and contributor documentation
others/README.md           Project overview, setup and usage
others/requirements.txt    Python dependency manifest
others/LICENSE             Project license
database/                  Placeholder for future database integration
tests/                     Automated tests
.github/workflows/         Required GitHub Actions workflow location
.gitignore                 Root-level Git ignore rules
```

## Application flow

1. `python -m backend.main` initializes the Qt application, loads the icon
   from `frontend/assets/`, and opens `frontend.window.FlowWindow`.
2. The frontend manages the system tray, response bubble, voice interaction,
   command cancellation and visual taskbar state.
3. `backend.brain` routes user requests to direct local commands, web research,
   or the AI planning flow. Provider keys are read from the root `.env` file.
4. `backend.agents.boss` builds and validates plans, schedules the research
   and computer specialists, passes bounded results from completed
   prerequisites to dependent tasks, tracks outcomes and synthesizes a
   response. Failed, partial, blocked or unverified prerequisites prevent
   dependent dispatch.
5. `backend.tool_registry` validates tool definitions and calls. Registered
   tools in `backend.tools` delegate to desktop controls, browser research and
   screen capture modules.
6. `backend.voice` records microphone input and transcribes it for the
   frontend.

The dependency direction is from the frontend into backend services. Backend
modules do not import the frontend. The `backend.agents` package depends on
backend contracts, planning, cancellation and the shared tool registry.

## Configuration and runtime data

- Copy `others/config/.env.example` to `.env` at the repository root and add
  provider credentials there. The root `.env` is ignored by Git.
- `backend.brain` writes `performance.log` at the repository root when it can.
- Screenshot capture defaults to `screenshot.png` in the process working
  directory.
- Flow's dedicated Chrome profile is stored under
  `%LOCALAPPDATA%\Flow\ResearchChrome`.
- Voice transcription uses the `base.en` Whisper model. Model caching is
  managed by the transcription dependency.
- There is no application database or persistent schema/migration layer.

## Tests and development

Run the complete test suite from the repository root:

```cmd
python -m pytest -v
```

Run the application from the repository root:

```cmd
python -m backend.main
```

The Windows CI workflow remains under `.github/workflows/`, compiles the
`backend`, `frontend` and `tests` packages, and runs pytest. Tests import the
application modules from `backend` and `frontend`.
