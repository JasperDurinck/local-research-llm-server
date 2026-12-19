# Sharing a machine, and running on a cluster

## On a machine with other work

Settings, Machine has three presets. They only fill in the values; save to use them.

| preset | what happens |
|---|---|
| Only for models | the models use their cores whenever there is work |
| Shared with others | the models freeze when other programs use more than 40% of the models' cores for 5 s, and go on 15 s after it got quiet; 4 GB of memory stay free |
| Only spare time | as above from 20%, and the models only get processor time nobody else wants |

Why freezing instead of sharing, when a program uses the same cores:

| | model | other program |
|---|---|---|
| alone | full speed | full speed |
| both at normal priority | almost stands still | much slower |
| model in background mode | waits, then goes on | full speed |
| model frozen | stops, goes on at the same word | full speed |

- A frozen model keeps its memory. If memory gets short, idle copies and models are unloaded; a busy one only when very little is left.
- `PAUSE_FOR` names programs that always go first. `POLITE_HOURS` limits these rules to certain hours, for example 8-18.
- Background mode starts at once, but ends only when the model is loaded again: the system does not raise priority without root. The server does that by itself.

## Copies of a model

`CORES` divided by "Cores per copy" gives the number of core sets. Each copy, and each other model, gets its own set while there is one free; then they work side
by side. A model's setting "Copies, at most" allows more of them when people wait longer than `COPY_WAIT_S`. Each copy needs the full memory. With one core set, more
copies would not help. On machines with several processors, choose the cores per copy so that a set does not cross from one processor to the next.

## A node with graphics cards, for example 64 threads and two cards of 80 GB

A start for the settings; **tested with simulated cards only, not on real ones yet.**

- **Cores:** many processors show two threads per real core (`lscpu`, "Thread(s) per core"). Count real cores: with 64 threads on 32 cores, use at most 32 for models.
  When the whole model is on the cards, a few cores per model are enough.
- **Cards:** each model goes on one card if it fits there, on a free one first. So two models on two cards **work at the same time**; two on one card take turns. A model too
  large for one card is divided over all of them. Choose cards yourself per model: Models, Configure, "Graphics cards" (`auto`, `all`, `0`, `0,1`). If there is no room,
  models that nobody uses are unloaded first. Only cards that the server was given count: Slurm does that, or start it with `CUDA_VISIBLE_DEVICES=0`.
- **Copies** of one model go on different cards, if there is one free.
- **Memory:** `MEM_CAP_GB` counts normal memory, not the memory of the cards. Raise it from 20 for larger models, because the check before loading uses the size of the model.
- **Many people at once:** raise "Slots per model". A card handles several requests side by side much better than a processor does.

## Under Slurm or another scheduler

The scheduler decides about cores and time; this server uses what it gets. Set `CORES` to `auto`. Example:

```bash
#!/bin/bash
#SBATCH --job-name=llm --partition=low --requeue
#SBATCH --cpus-per-task=16 --mem=48G --time=12:00:00
cd /path/to/local-research-llm-server
scripts/config.sh set CORES auto
scripts/config.sh set THREADS 4
scripts/config.sh set MEM_CAP_GB 44
trap 'scripts/stop.sh all' TERM EXIT
scripts/gateway.sh start
while scripts/gateway.sh running; do sleep 30 & wait $!; done
```

- Background jobs that were interrupted run again after the next start. Open chats and requests end with an error.
- `data/` must be on a disk that all nodes see, and only one server may use it at a time.
- People reach it with a tunnel: `ssh -N -L 8080:NODE:8080 login-node` needs `HOST` set to the node's address; read "Network" in the README first. Without that,
  `ssh -J login-node -N -L 8080:127.0.0.1:8080 NODE` works with the default.
- Bookings here only divide the model between people. They do not reserve nodes.

**Not tested on a real cluster yet.** Reading the assigned cores is tested; the job script is an example.
