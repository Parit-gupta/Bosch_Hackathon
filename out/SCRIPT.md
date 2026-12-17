# Day 1 checkpoint script: walking the mentors through PROFILE.md and the charts

**Checkpoint question:** *"Show us how you explored the logs, what key patterns you found, and what early signals indicate risk."*
**Time:** about 3 minutes. **Open beforehand:** `out/PROFILE.md` (GitHub or VS Code preview) and the `out/charts/` folder.
**Rule for you:** say only what is on the screen. If asked something you don't know, say *"I'd need to check that; here's what the data shows"*. Mentors reward that.

---

## 0. Words you need (read once before presenting)

| Word | Plain meaning |
|---|---|
| **Log line** | One line a program writes to a file: time, which part of the system wrote it, how serious it is, and a message. |
| **OpenStack** | Software that runs a private cloud: it creates and deletes virtual machines (VMs). |
| **nova-api** | The front door: receives requests like "create a VM", "list my VMs". |
| **nova-compute** | The worker on the physical server: actually builds, starts and deletes VMs. |
| **nova-scheduler** | Decides which physical server a new VM goes on. |
| **Level** | How serious a line is: INFO (normal), WARN (something odd), ERROR (something failed), FATAL (very serious). |
| **Template** | The "shape" of a message with the changing parts blanked out. `Took 21.3 seconds to build instance` and `Took 30.1 seconds to build instance` are the same template: `Took <NUM> seconds to build instance`. We find them automatically with a tool called **Drain3**. |
| **Window** | We cut time into equal slices (here **10 minutes**) and count things per slice, per service. |
| **Baseline** | What "normal" looks like. We pick the calmest 35 % stretch of the timeline (fewest errors/warnings) automatically, without looking at any answers. Shown as the **green band** on charts. |
| **p95 latency** | "95 % of requests were faster than this." A good measure of how slow the slow cases are. |
| **z-score** | How unusual a value is compared with normal. Around 0 = normal; above 3.5 = we take notice. |
| **Parse rate** | Share of lines we managed to read into a table. |

---

## 1. "How did you explore the logs?" (show the top of PROFILE.md, ~40 s)

**Show:** the "Files and parsing" section and its file table.

**What it means:** we pointed one command at the whole dataset folder; it worked out the log format by itself, read every line, and turned it into a table.

**Say:**
> "We ran one command on the full OpenStack dataset: four files. It recognised the format automatically and read **207,820 lines, 100 % of them**, covering about **64 hours**, from 14 to 17 May 2017. The fourth file, `anomaly_labels.txt`, is the answer key; our tool **skips label files on purpose**, so we never read the answers while analysing. Each line became a row with time, service, level, message template, request and VM IDs, response time and resource usage, saved as a Parquet table."

**If asked "what if the format is different?":** "There's a fallback parser that finds a timestamp and a level in any line. We tested it on 13 other log types we never tuned on; all 13 parsed at 100 %."

---

## 2. "What is in the logs?" (services + levels, ~30 s)

**Show:** the "Services" and "Levels" tables, then `charts/levels.png`.

**What the levels chart shows:** a bar per level, on a log scale (each step up the axis is 10× more). INFO dominates.

**Say:**
> "Three services: **nova-compute** and **nova-api** each write about half the lines; the scheduler writes very few. **98.4 % of lines are INFO**, normal activity. There are **3,118 warnings** and **196 errors**, and almost all errors come from **nova-compute** (192 of 196). So if something is going wrong, nova-compute is where to look."

---

## 3. "What patterns did you find?" (templates, ~30 s)

**Show:** `charts/top_templates.png` and the "Top 15 templates" table.

**What it shows:** the 15 most common message shapes, longest bar = most common. Labels read: template ID, highest level seen, start of the message.

**Say:**
> "Drain3 grouped 207,820 lines into just **59 message templates**. The top ones are routine: API requests (`GET ... status ... time`), image-cache checks every few minutes, and VM lifecycle events: 'Creating image', 'VM Started', 'Took N seconds to build instance'. That last one matters later: it tells us **how long each VM took to build**."

**Then the "Top ERROR/WARN templates" tables:**
> "The errors are a single Python traceback from the image-cache task, `Disk info file is invalid: qemu-img failed`, split over several lines. The most common warning is 'Unknown base file', **3,059 times**, also from the image cache."

---

## 4. "What does normal look like?" (volume + baseline, ~30 s)

**Show:** `charts/volume_per_service.png` and the "Baselines per service" table.

**What it shows:** lines written per 10-minute window, one line per service. Gaps = times with no logs at all in the dataset (the three files cover three separate stretches). Green band = the baseline we picked automatically.

**Say:**
> "Normal traffic is steady: about **700 lines per 10 minutes** from nova-api and about **630** from nova-compute. The tool picked **16 May 13:30 to 17 May 12:10** as the calm baseline, without looking at the answers. From that baseline we learned normal values per service; for example nova-compute's **95th-percentile VM build time is about 21 seconds**."

**One thing they may notice:** after about 07:00 on 17 May, nova-api's line drops to almost zero and nova-compute's flattens at ~400. *Honest reading:* "API requests stop in the last hours of the data, so nova-compute only logs its periodic checks. We note it; we don't claim a cause."

---

## 5. "What early signals indicate risk?" (the key part, ~50 s)

### 5a. Latency: the real early warning
**Show:** `charts/latency_p95.png`.

**What it shows:** the slowest-5 % response time per window. Blue (bottom) = nova-api requests, under half a second. Orange (top) = nova-compute VM build times, about 21 seconds normally.

**Say (point at the left, 14 May):**
> "This is the strongest signal. In the first stretch, which is the file where the dataset authors **injected failures**, nova-compute's VM build time jumps from its normal **21 seconds to about 30–32 seconds**, roughly **z = 8 to 10**, far outside normal. The log lines behind it say things like *'Took 51.59 seconds to build instance'*. Everywhere else the line is flat. Afterwards we checked against the dataset's answer key: our per-VM check flagged **all 4 VMs labelled as failing, and 1 healthy one** (precision 0.8, recall 1.0)."

**Be precise if asked "how early?":** it is caught within about **1 minute** after the first failing VM starts. That's fast detection, not a long-range early warning. Don't claim it warned before the failure.

### 5b. Error spikes: found, and honestly labelled
**Show:** `charts/error_rate.png`, then "Top 3 error spikes" in PROFILE.md with its log lines.

**What it shows:** share of lines that are ERROR per window. Tall thin blue spikes = nova-compute.

**Say:**
> "These spikes are the image-cache traceback, about **24 error lines every few hours**. Our profile checks whether a spike also happens during normal times: it does, **7 times in the baseline**, so we label it **a recurring pattern, not a new risk**. Here are three real lines, with file and line number, so anyone can open the file and check."

### 5c. Late-appearing warnings
**Show:** the "WARN/ERROR templates that appear only late" section.

**Say:**
> "We also look for warning or error message types that only appear late in the timeline, a classic sign of something new breaking. For this dataset there are **none**. On the BGL supercomputer logs, the same check finds five, like 'Lustre mount FAILED', each with real lines."

---

## 6. Resource charts (only if asked, ~20 s)

**Show:** `charts/ram_pct.png`, `charts/vcpu_pct.png`, `charts/disk_pct.png`. Only nova-compute reports resources.

**What they show:** share of the server's RAM, virtual CPUs and disk used by VMs, read from the 'Final resource view' lines.

**Say:**
> "RAM use stays around **3–4 %** and vCPU around **4–6 %**: the server is mostly idle. Disk shows **above 100 %** because OpenStack reports more disk promised to VMs than the physical disk has (`used_disk=20GB` on `phys_disk=15GB`), which is overcommitment, a known OpenStack setting. No resource trend before the failures, so resources are not the warning sign here; latency is."

---

## 7. Close (~10 s)
> "So: we read everything automatically and found that one service, nova-compute, carries almost all errors. We separated a recurring harmless error from real signals, and the signal in the failure period was **VM build time rising about 50 %**, which pointed at exactly the 4 failing VMs. Every number comes from code, and every claim points to real log lines. The Correlation and Prediction agents turn these signals into incidents, a risk rating and a recommended action."

---

## Likely questions and safe answers

| Question | Answer |
|---|---|
| How did you choose "normal"? | The calmest 35 % stretch: the lowest share of warnings and errors. Chosen by code, without labels. |
| Did you use the labels? | No. The label file is skipped when reading; labels will only be used to score ourselves tomorrow. |
| Why 10-minute windows? | Picked automatically from how long the data runs: about 150–400 windows in total. |
| Why are errors not your main signal? | Because the same errors happen in normal periods. Flagging them would be a false alarm. |
| What if the logs are a totally different system? | Same command; the format is detected automatically, with a fallback for unknown formats. 13 unseen log types parsed at 100 %. |
| How long does it take? | About 12 seconds for 207,820 lines on a laptop. |
| How accurate is it? | Scored with `python -m logpulse eval` against the dataset's own labels. OpenStack, per VM: 4 of 4 failing VMs found, 1 false alarm out of 2,065 healthy VMs. BGL supercomputer logs, per window: precision 0.67, recall 0.79; about 4 in 10 of its anomalies are FATAL lines the admins didn't label as alerts. |
| Did it warn early? | Not really: about 1 minute after the first failing VM started. Fast detection, not a long-range forecast. |
| What does the LLM do? | Nothing on Day 1. All numbers and text here come from code. An LLM may only reword facts later, and a Verifier rejects any number it invents. |
