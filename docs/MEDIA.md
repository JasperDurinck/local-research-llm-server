# Files, pictures and speech

Four things an admin can switch on, each on its own, under Settings, Files and speech. All are off at first, and everything happens on this machine.

| | what people get | needs |
|---|---|---|
| **Documents** | add PDF, Word (.docx) and text files to a question | nothing: every model can use the text |
| **Pictures** | add photos, figures and scanned pages | a model that looks at pictures, for example `qwen3.5-2b` |
| **Speak instead of typing** | a microphone button; the text appears in the box, to read before it is sent | a speech to text model, for example `qwen3-asr-0.6b` |
| **Read answers aloud** | a button under each answer | a text to speech model, for example `kokoro-82m` (English only) |

A button only shows when the switch is on, the person's group may use it (Settings, Groups), and there is a model on disk that can do it. The admin page says
what is missing. For trying it all without a real model: choose `fake` there, and the model `fake` in the chat.

## In the chat

- The paper clip, dragging a file into the window, or pasting a picture. At most 10 files in one message.
- **Long documents:** the box shows about how many tokens a file costs. Type `1-3, 7` next to it to send only those pages.
- **Scanned pages** have no text. They are sent as pictures if the model can look at them; otherwise the page says so. At most the first 20 of a document.
- Pictures are made smaller in the browser before they are sent, and hidden data in them, such as the place where a photo was taken, is left out.
- If you switch to a model that cannot look at pictures, the chat goes on and that model is told that there was a picture.
- On a processor without a graphics card, looking at a picture takes much longer than reading text. Later questions about the same
  picture are quick.
- An agent with its own model opens with that model, so an agent for pictures always has one that can see.

## What is kept

- Of a document: its text, and pictures of scanned pages. The file itself is not kept. Click a file in the chat to see exactly what the model gets.
- Files of a temporary chat are never stored: they stay in the page and go along with each question. An admin can keep pictures in a folder of their own (`FILES_DIR`).
- Files belong to their chat: people you share it with can see them, and they are deleted with it. Files in no chat go after a day.
- Recordings and spoken answers are never stored. The request log never holds pictures. If the admin lets it store questions and
  answers (off at first, and the Usage page tells everyone), the text of documents is part of the question.

## Safety

- Files are read in a separate process with limits on memory and time, because a file from outside can be broken or harmful.
- Addresses of pictures are refused: the model server would open them, and so reach the network. Send the picture itself.
- Filters for personal data also read the text of documents. They cannot read pictures, so pictures are refused while a filter for questions or a check of
  your own is active.
- Text in a document can try to give the model orders. The model is told that it is information only, but a small model can still be misled. Be careful with
  files from strangers in an agent that can change something.
- **Reading is not proof.** Models misread numbers in pictures and names in speech. Check what matters, and do not use this for clinical decisions.

## From a program

In the form of the OpenAI libraries, with the file in the request:

```python
import base64
data = lambda path, kind: f"data:{kind};base64," + base64.b64encode(open(path, "rb").read()).decode()
r = client.chat.completions.create(model="qwen3.5-2b", messages=[{"role": "user", "content": [
    {"type": "file", "file": {"filename": "report.pdf", "file_data": data("report.pdf", "application/pdf")}},
    {"type": "image_url", "image_url": {"url": data("gel.png", "image/png")}},          # PNG or JPEG
    {"type": "text", "text": "Does the figure agree with the report?"}]}])
```

Several questions about one file: add it once, then refer to it. Without a chat it is kept for a day.

```bash
curl -s "http://127.0.0.1:8080/v1/attachments?name=report.pdf" -H "Authorization: Bearer $KEY" --data-binary @report.pdf      # -> {"id": "att_...", "pages": 12, ...}
curl -s http://127.0.0.1:8080/v1/chat/completions -H "Authorization: Bearer $KEY" -d '{"messages": [{"role": "user", "content": [
  {"type": "attachment", "id": "att_...", "pages": "1-3"}, {"type": "text", "text": "Which samples failed?"}]}]}'
```

| call | |
|---|---|
| `POST /v1/attachments?name=report.pdf` | the bytes of the file as body; the answer gives `id`, `pages`, `scanned_pages`, `estimated_tokens` |
| `GET /v1/attachments`, `GET` / `DELETE /v1/attachments/{id}` | my files; about one; delete it |
| `GET /v1/attachments/{id}/content` | the text as the model gets it, or the picture; `?page=3` for a scanned page |
| `POST /v1/audio/transcriptions` | a form with `file` (WAV, MP3, FLAC), and optionally `language`, `prompt`, `response_format` (`json` or `text`) |
| `POST /v1/audio/speech {"input", "voice"?, "speed"?, "lang"?}` | a WAV file, at most 4000 characters at a time |

`GET /v1/me` says under `media` what your account can use now. Files work with `/v1/chat/completions`, also with agents and tools, and in background jobs. Tasks,
batches and stored chats (`/v1/chats`) take text only. Errors: 403 `not_available` = switched off, not allowed, or no model for it; 400 = the file cannot be used, with the reason.

## Adding a model that can do more

On the page Models, search Hugging Face. If the repository has a second file for pictures or sound (`mmproj`), choose it and tick what the model is made for. Or
in `models.toml`:

```toml
can = ["image"]                 # "image", "transcribe", "speak"
mmproj = "mmproj-F16.gguf"      # the second file in the same repository
mmproj_sha256 = "..."
mmproj_gb = 0.67
```

It must be a model that the installed llama.cpp supports. Tried here: `qwen3.5-2b` for pictures, `qwen3-asr-0.6b` and `kokoro-82m` for speech. The other
entries with `can` in `models.toml` belong to the same family but have not been tried. Video, and speaking with a model in real time, are not possible.
