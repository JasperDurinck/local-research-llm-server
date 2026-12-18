# The same question for many inputs

For programs: extracting fields, scoring, checking data, monitoring, prediction with context. You store the instructions and the output
format once as a **task**; each call then sends only the input. The answer always has your format, and every input is judged on its own.

## In short

```python
import sys; sys.path.insert(0, "/path/to/local-research-llm-server/client"); import llm      # or plain HTTP, below

llm.define_task("spectrum_check",
    instructions="You check the record of one MALDI-TOF spectrum. good: can be used. doubtful: a person must look. bad: measure again.",
    schema={"type": "object", "additionalProperties": False, "required": ["reason", "quality"],
            "properties": {"reason": {"type": "string", "maxLength": 120},
                           "quality": {"type": "string", "enum": ["good", "doubtful", "bad"]}}},
    examples=[{"input": {"peaks": 3, "snr": 2}, "output": {"reason": "almost no signal", "quality": "bad"}}],
    max_tokens=80, abstain=True)

llm.run_task("spectrum_check", {"peaks": 120, "snr": 35})                          # one, now
llm.run_tasks("spectrum_check", records, context={"instrument": "M2"})             # up to 256, wait for all
for r in llm.batch_results(llm.submit("spectrum_check", thousands)): save(r)       # up to 10,000, in the background
```

## Which call

| you have | use | priority |
|---|---|---|
| one input, and something waits for it (a live signal) | `POST /v1/tasks/{name}/run {"input"}` | before background work |
| up to 256 | the same with `{"inputs": [...]}`, and `"stream": true` to get each result when it is there | same; `"priority": "low"` to let others go first |
| many, or nobody waits | `POST /v1/batches` | after everyone else; goes on after a restart |

Do not send many requests at once yourself. The server knows how many inputs the machine can do at the same time and keeps it busy.

## What makes it fast: the order of the prompt

```
[ instructions + format + examples ]  [ context of this call ]  [ input ]
  read once, then from the cache        read once per call        read each time
```

The server takes care of the caching; you decide what goes where:

- **The same for every call** (rules, definitions, examples): in the task. Here it costs nothing after the first time.
- **The same for this run** (instrument, date, earlier results, a measured baseline): `"context"`.
- **Different each time**: the input. Keep it small, and leave out fields that do not matter.
- Keep answers short. On the CPU, writing one token costs as much as reading about four.
- `"keep_alive": 30` in the task keeps the model loaded between periodic runs.

The first input also reads the shared part; each next one reads only what is new, which is several times quicker. On a processor one input at a time
is as fast as two, so that is what the server does. On a GPU it runs as many at once as the model has slots (`parallel` in `models.toml`).

## The task

`PUT /v1/tasks/{name}` with:

| field | meaning |
|---|---|
| `instructions` | required |
| `schema` | JSON Schema of the output. A grammar enforces it, so the answer always parses. Without it you get text |
| `examples` | `[{"input", "output"}]`. Two or three good ones help a small model more than longer instructions |
| `max_tokens` | for the answer, standard 256. Set it tight |
| `think`, `think_tokens` | let the model reason first, for at most this many tokens (standard 400); they come on top of `max_tokens`. Much slower |
| `abstain` | the model may say "cannot tell", for each field that is an `enum`, a boolean or a number. That field is then `null` in the output and listed in `abstained` |
| `probabilities` | the model's probability for each answer of fields that are a boolean or an `enum` of texts |
| `model`, `temperature` (0), `seed` (0), `keep_alive`, `description` | |

Put a short `reason` field **before** the decision in the schema: the model then argues first. That often helps and costs less than `think`.

## A call and its result

```bash
curl -s http://127.0.0.1:8080/v1/tasks/spectrum_check/run -H "Authorization: Bearer $KEY" \
  -d '{"inputs": [{"peaks": 120, "snr": 35}, {"peaks": null}], "context": {"instrument": "M2"}}'
```
```json
{"results": [
  {"index": 0, "ok": true, "output": {"reason": "strong signal", "quality": "good"}, "abstained": [], "model": "lfm2.5-8b-a1b",
   "version": "3f9c01ab77de", "finish_reason": "stop", "tokens": {"cached": 754, "new": 35, "output": 17}, "seconds": {"prefill": 1.1, "decode": 1.7, "total": 2.8}},
  {"index": 1, "ok": true, "output": {"reason": "no peak count given", "quality": null}, "abstained": ["quality"], "model": "lfm2.5-8b-a1b", "version": "3f9c01ab77de"}],
 "summary": {"n": 2, "ok": 2, "failed": 0, "abstained": 1, "tokens": {"cached": 1508, "new": 70, "output": 29}, "seconds": 5.6}}
```

- Three outcomes, so check all three: `ok: false` (with `error`; the other inputs go on), fields in `abstained`, or a complete `output`.
- `reasoning` holds the thinking if there was any, `probabilities` looks like `{"quality": {"good": 0.71, "doubtful": 0.2, "bad": 0.09}}`.
- With `"stream": true` you get one JSON object per line as they finish, and a last line with `summary`.
- `"task": {...}` with the name `_inline` runs a definition without storing it.
- A send that is refused because the queue is full, or because the model was just unloaded, is tried again three times for `inputs` and batches.

## Batches

| call | what it does |
|---|---|
| `POST /v1/batches {"task": name or definition, "inputs", "context"?, "tag"?, "parallel"?}` | start; returns `{"id": "b_..."}`. At most 10,000 inputs and 10 MB |
| `GET /v1/batches/{id}?wait=30` | `status`, `done`, `ok`, `failed`, `abstained`, `about_s_left`; waits up to 60 s for the end |
| `GET /v1/batches/{id}/results?after=0` | results so far, in the order they finished; go on with `after` = `next` |
| `POST /v1/batches/{id}/resume` | go on with one that was stopped, and try failed inputs again |
| `DELETE /v1/batches/{id}` | stop it; a second time deletes it |
| `GET /v1/batches` | all of mine. Also on the page API, with progress and download |

The task is copied when the batch starts, so changing it later does not mix two versions. `status` is `queued`, `running`, `done`, `cancelled`,
`failed` or `paused`: an admin unloaded the model, or it was stopped with cancel. `note` says what it waits for, such as the hours set for
background work. Batches of one account run one after the other. They are deleted 7 days after they end.

## For scientific use

- **Store `version` and `model` with every result.** `version` changes with anything in the task that can change an answer.
- **Same input, same answer?** Nearly: temperature 0 and a fixed seed, but the last decimals can differ with the cache and with the hardware, and
  now and then that tips a close call. Keep the results themselves; do not count on making them again.
- **Probabilities are not calibrated.** They are the model's own weights of the allowed answers where it chose, after the fields before it.
  With a `reason` field first they say how well the answer fits that reason, so they are often near 0 or 1. Fit a calibration on labelled
  data of your own before you use a threshold, and check it again when `version` or `model` changes.
- **Abstaining is a judgement of the model too.** With `probabilities` you see how strongly it leaned to "cannot tell", and can set your own
  threshold. Measure on labelled data how often it abstains and how often it is right when it answers; this differs a lot between models.
- **Test first on 50 to 100 labelled examples**, kept apart from the examples in the task.
- **Do not let the model count, compare or calculate.** Compute features, differences and thresholds in your code and give them as input.
- **Inputs do not see each other.** To compare with earlier data, put a summary of that in `context`.

## For monitoring

- Give every call a time limit on your side, and decide what happens without an answer. The model may be loading (20 s) or someone may be chatting.
- `GET /v1/load` says how busy the machine is and about how long a new request waits.
- Filter with fixed rules first and ask the model only about what stands out.
- To stop: send a header `X-Client-Id` with the call and `POST /v1/cancel {"client_id"}`.
- Develop with `"model": "fake"`: the same API, instant answers that fit your schema.

## A prediction that needs a tool

A task answers in one go and cannot call tools. If your program knows what is needed, get it there and pass it as `context` or input: faster and
more reliable. If the model must decide what to look up, use a chat request or job with `"use_tools"` (see the guide for own tools), and then a
task to bring its answer into your format.
