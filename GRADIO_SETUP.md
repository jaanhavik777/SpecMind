# SpecMind — Gradio / Hugging Face Spaces Setup

This guide covers deploying SpecMind's Gradio interface (`app.py`) on a free **Hugging Face Space**.

## What `app.py` includes

- **Index Repository**: Clone and index any public GitHub repository (`https://github.com/owner/repo`).
- **Find Relevant Code (Semantic)**: Vector + keyword retrieval via `all-MiniLM-L6-v2` and `faiss-cpu`.
- **Find Text or Name (Exact)**: Direct SQLite lookup for symbols, filenames, and literal text.
- **Stats**: Live counts of indexed chunks, files, functions, classes, and text blocks.

Ollama is not bundled on a free CPU/ZeroGPU Space, so the Gradio app focuses on indexing and retrieval.

## 1. Create the Space

1. Open <https://huggingface.co/new-space>.
2. Choose **Gradio** → **Blank**.
3. Pick **Free** hardware (you do not need a storage bucket; indexes can be rebuilt from GitHub URLs anytime).
4. Create the Space (public or private).

## 2. Space `README.md` metadata

When you create a Gradio Space on Hugging Face, the Space's own `README.md` already includes the YAML frontmatter Hugging Face needs. Keep it at the top of the Space's `README.md`:

```yaml
---
title: SpecMind
emoji: 🔎
colorFrom: blue
colorTo: indigo
sdk: gradio
app_file: app.py
pinned: false
---
```

Hugging Face automatically installs `gradio` for Gradio Spaces, so `requirements.txt` does not need to be modified.

## 3. Push the code

Commit your changes locally and push to your Space remote:

```powershell
git add .
git commit -m "Add Gradio app for Hugging Face Space"
git remote add hf https://huggingface.co/spaces/<your-hf-username>/<your-space-name>
git push hf main
```

When prompted for a password, use a Hugging Face **User Access Token** with **Write** permission (<https://huggingface.co/settings/tokens>).

If the Space already has an initial commit with its generated `README.md` / `.gitattributes`, pull with rebase or push the files directly from the Space UI (or run `git push --force hf main` if you've added the YAML frontmatter above).

## 4. Build and use

1. Check the **Logs** tab on your Space until dependencies finish installing and Gradio launches on port `7860`.
2. Open the **Index Repository** tab, paste a public GitHub URL (for example `https://github.com/jaanhavik777/SpecMind`), and click **Build Index**.
3. Switch to **Find Relevant Code (Semantic)** or **Find Text or Name (Exact)** to search the indexed codebase.

## Notes

- **ZeroGPU / CPU**: SpecMind uses `all-MiniLM-L6-v2` and `faiss-cpu`, which run on CPU without `@spaces.GPU`.
- **Ephemeral storage**: Without persistent storage attached, `specmind.db` resets when the Space restarts or sleeps—simply re-run **Build Index** when needed.
