# Findings: `data\raw\OpenStack`

Milestone 2 report from run `20261207T114439Z-702a` (`python -m logpulse detect`). Every number comes from code; every anomaly links to real log lines.

## Summary

Parsed 207,820 lines from 4 file(s) (format: openstack; parse rate 100.0%), from 2017-05-14 19:39:01.445000 to 2017-05-17 12:02:35.320000, across 3 service(s): nova-compute, nova-api, nova-scheduler. Levels: INFO 204,506, WARN 3,118, ERROR 194, FATAL 2. Key events: 196 errors, 3,118 warnings, 6,253 slow requests. 8 anomalies confirmed (0 need human review). Most affected: nova-compute (8). Earliest signal: A-0001 in nova-compute at 2017-05-14 21:00:00: p95_latency_ms 2.976e+04 vs baseline 2.106e+04 (z 8.3).

## How the Log Analysis Agent decides

- **Normal** = baseline, the quietest 35 % of the timeline: 2017-05-16 13:30:00 → 2017-05-17 12:10:00.
- **Windows** of 600 s per service. Four window detectors vote: D1 robust z-score (≥ 3.5 and beyond the baseline's 99.5th percentile) on error rate, volume, latency p95, 5xx and resources · D2 message types never seen in the baseline · D3 unusual mix of known message types (PCA) · D4 outlier (IsolationForest).
- **Sessions** (all events of one VM instance or HDFS block): D1 on its slowest operation and error count, D2, D3, and D5, a model of normal event order that flags events it does not expect.
- **An anomaly needs ≥ 2 detectors to agree, or D1 alone with z ≥ 6.0.** Volume spikes where nothing else moves and that last one window are labelled normal (S5). Fewer than 3 evidence lines → *needs human review*.

## What the agent did (from the run trace)

| step | ms | output |
|---|---|---|
| ingest | 7408 | {"files": 4, "formats": {"skipped": 1, "openstack": 3}, "events": 207820, "parse_rate": 1.0, "templates": 59} |
| windows_and_baseline | 420.8 | {"window_s": 600.0, "n_windows": 557, "baseline_start": "2017-05-16 13:30:00", "baseline_end": "2017-05-17 12:10:00", "n_sessions": 2069} |
| window_detectors_D1_D4 | 980.7 | {"D1": 26, "D2": 0, "D3": 1, "D4": 10} |
| session_detectors_D1_D2_D3_D5 | 220.1 | {"n_sessions": 2069, "baseline_sessions": 1314, "gapped_sessions": 1, "fired": {"D1": 5, "D2": 0, "D3": 2, "D5": 3}, "anomalies": 5} |
| fusion_spikes_evidence | 39.1 | {"confirmed": 8, "normal_spikes": 0} |
| findings | 4 | {"anomalies": 8} |


## Detector activity

- Window votes: {"D1": 26, "D2": 0, "D3": 1, "D4": 10} of 557 service-windows.
- Sessions: 2,069 (1,314 start in the baseline; 1 span a collection gap and are judged on D1 only). Votes: {"D1": 5, "D2": 0, "D3": 2, "D5": 3}.
- Confirmed anomalies: **8** (3 window, 5 session); normal spikes: 0.

## All confirmed anomalies

| id | scope | service | start | detectors | severity | strongest signal | review |
|---|---|---|---|---|---|---|---|
| A-0001 | window | nova-compute | 2017-05-14 21:00:00 | D1 | medium | p95_latency_ms 2.976e+04 vs baseline 2.106e+04 (z 8.3) | no |
| A-0002 | session | nova-compute | 2017-05-14 21:07:37 | D1 | high | max_latency_ms 4.281e+04 vs baseline 2.054e+04 (z 21.7) | no |
| A-0003 | session | nova-compute | 2017-05-14 21:08:40 | D1 | medium | max_latency_ms 3.032e+04 vs baseline 2.054e+04 (z 9.5) | no |
| A-0004 | window | nova-compute | 2017-05-14 21:40:00 | D1 | high | p95_latency_ms 3.165e+04 vs baseline 2.106e+04 (z 10.1) | no |
| A-0005 | session | nova-compute | 2017-05-14 21:42:42 | D1 | high | max_latency_ms 5.159e+04 vs baseline 2.054e+04 (z 30.2) | no |
| A-0006 | session | nova-compute | 2017-05-14 21:44:37 | D1 | medium | max_latency_ms 2.761e+04 vs baseline 2.054e+04 (z 6.9) | no |
| A-0007 | session | nova-compute | 2017-05-14 21:46:48 | D1 | high | max_latency_ms 3.212e+04 vs baseline 2.054e+04 (z 11.3) | no |
| A-0008 | window | nova-compute | 2017-05-16 16:30:00 | D1, D4 | medium | error_rate 0.0375 vs baseline 0 (z 3.8) | no |


## Top anomalies with evidence

### A-0005 · high · nova-compute · 2017-05-14 21:42:42 → 2017-05-14 21:43:56

Session: `a445709b-6ad0-40ec-8860-bec60b6ca0c2`

- **D1**: max_latency_ms 5.159e+04 vs baseline 2.054e+04 (z 30.2)

Evidence (file:line):

```text
openstack_abnormal.log:16633  nova-compute.log.2017-05-14_21:56:26 2017-05-14 21:42:42.319 2931 INFO nova.compute.claims … fc-8438-ceb520b5a8c2 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: a445709b-6ad0-40ec-8860-bec60b6ca0c2] Attempting claim: memory 2048 MB, disk 20 GB, vcpus 1 CPU
openstack_abnormal.log:16634  nova-compute.log.2017-05-14_21:56:26 2017-05-14 21:42:42.320 2931 INFO nova.compute.claims [req-5b5b0c22-ccce-41fc-8438-ceb520b5a8c2 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: a445709b-6ad0-40ec-8860-bec60b6ca0c2] Total memory: 64172 MB, used: 512.00 MB
openstack_abnormal.log:16635  nova-compute.log.2017-05-14_21:56:26 2017-05-14 21:42:42.321 2931 INFO nova.compute.claims [req-5b5b0c22-ccce-41fc-8438-ceb520b5a8c2 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: a445709b-6ad0-40ec-8860-bec60b6ca0c2] memory limit: 96258.00 MB, free: 95746.00 MB
openstack_abnormal.log:16728  nova-compute.log.2017-05-14_21:56:26 2017-05-14 21:43:33.762 2931 INFO nova.compute.manage … -8438-ceb520b5a8c2 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: a445709b-6ad0-40ec-8860-bec60b6ca0c2] Took 50.72 seconds to spawn the instance on the hypervisor.
openstack_abnormal.log:16731  nova-compute.log.2017-05-14_21:56:26 2017-05-14 21:43:33.901 2931 INFO nova.compute.manager [req-5b5b0c22-ccce-41fc-8438-ceb520b5a8c2 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: a445709b-6ad0-40ec-8860-bec60b6ca0c2] Took 51.59 seconds to build instance.
openstack_abnormal.log:16785  nova-compute.log.2017-05-14_21:56:26 2017-05-14 21:43:56.880 2931 INFO nova.compute.manager [-] [instance: a445709b-6ad0-40ec-8860-bec60b6ca0c2] VM Stopped (Lifecycle Event)
```

### A-0002 · high · nova-compute · 2017-05-14 21:07:37 → 2017-05-14 21:08:42

Session: `544fd51c-4edc-4780-baae-ba1d80a0acfc`

- **D1**: max_latency_ms 4.281e+04 vs baseline 2.054e+04 (z 21.7)

Evidence (file:line):

```text
openstack_abnormal.log:11901  nova-compute.log.2017-05-14_21:27:09 2017-05-14 21:07:37.102 2931 INFO nova.compute.claims … 95-a0c8-83fba00530b6 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 544fd51c-4edc-4780-baae-ba1d80a0acfc] Attempting claim: memory 2048 MB, disk 20 GB, vcpus 1 CPU
openstack_abnormal.log:11902  nova-compute.log.2017-05-14_21:27:09 2017-05-14 21:07:37.103 2931 INFO nova.compute.claims [req-d6143bd4-9784-4e95-a0c8-83fba00530b6 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 544fd51c-4edc-4780-baae-ba1d80a0acfc] Total memory: 64172 MB, used: 512.00 MB
openstack_abnormal.log:11903  nova-compute.log.2017-05-14_21:27:09 2017-05-14 21:07:37.103 2931 INFO nova.compute.claims [req-d6143bd4-9784-4e95-a0c8-83fba00530b6 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 544fd51c-4edc-4780-baae-ba1d80a0acfc] memory limit: 96258.00 MB, free: 95746.00 MB
openstack_abnormal.log:11980  nova-compute.log.2017-05-14_21:27:09 2017-05-14 21:08:19.736 2931 INFO nova.compute.manage … -a0c8-83fba00530b6 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 544fd51c-4edc-4780-baae-ba1d80a0acfc] Took 41.81 seconds to spawn the instance on the hypervisor.
openstack_abnormal.log:11983  nova-compute.log.2017-05-14_21:27:09 2017-05-14 21:08:19.900 2931 INFO nova.compute.manager [req-d6143bd4-9784-4e95-a0c8-83fba00530b6 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 544fd51c-4edc-4780-baae-ba1d80a0acfc] Took 42.81 seconds to build instance.
openstack_abnormal.log:12035  nova-compute.log.2017-05-14_21:27:09 2017-05-14 21:08:42.508 2931 INFO nova.compute.manager [-] [instance: 544fd51c-4edc-4780-baae-ba1d80a0acfc] VM Stopped (Lifecycle Event)
```

### A-0008 · medium · nova-compute · 2017-05-16 16:30:00 → 2017-05-16 16:40:00

- **D1**: error_rate 0.0375 vs baseline 0 (z 3.8)
- **D4**: isolation-forest outlier; top features: error_rate, T42, T56

Evidence (file:line):

```text
openstack_normal2.log:10142  nova-compute.log.1.2017-05-17_12:02:35 2017-05-16 16:30:35.360 2931 ERROR oslo_service.periodic_task [req-addc1839-2ed5-4778-b57e-5854eb7b8b09 - - - - -] Error during ComputeManager._run_image_cache_manager_pass
openstack_normal2.log:10143  nova-compute.log.1.2017-05-17_12:02:35 2017-05-16 16:30:35.360 2931 ERROR oslo_service.periodic_task Traceback (most recent call last):
openstack_normal2.log:10144  nova-compute.log.1.2017-05-17_12:02:35 2017-05-16 16:30:35.360 2931 ERROR oslo_service.periodic_task   File "/usr/lib/python2.7/dist-packages/oslo_service/periodic_task.py", line 220, in run_periodic_tasks
openstack_normal2.log:10145  nova-compute.log.1.2017-05-17_12:02:35 2017-05-16 16:30:35.360 2931 ERROR oslo_service.periodic_task     task(self, context)
openstack_normal2.log:10146  nova-compute.log.1.2017-05-17_12:02:35 2017-05-16 16:30:35.360 2931 ERROR oslo_service.periodic_task   File "/usr/lib/python2.7/dist-packages/nova/compute/manager.py", line 6743, in _run_image_cache_manager_pass
openstack_normal2.log:10147  nova-compute.log.1.2017-05-17_12:02:35 2017-05-16 16:30:35.360 2931 ERROR oslo_service.periodic_task     self.driver.manage_image_cache(context, filtered_instances)
```

### A-0007 · high · nova-compute · 2017-05-14 21:46:48 → 2017-05-14 21:47:43

Session: `1643649d-2f42-4303-bfcd-7798baec19f9`

- **D1**: max_latency_ms 3.212e+04 vs baseline 2.054e+04 (z 11.3)

Evidence (file:line):

```text
openstack_abnormal.log:17164  nova-compute.log.2017-05-14_21:56:26 2017-05-14 21:46:48.622 2931 INFO nova.compute.claims … 48-9e29-14127a9a6d9a 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 1643649d-2f42-4303-bfcd-7798baec19f9] Attempting claim: memory 2048 MB, disk 20 GB, vcpus 1 CPU
openstack_abnormal.log:17165  nova-compute.log.2017-05-14_21:56:26 2017-05-14 21:46:48.624 2931 INFO nova.compute.claims [req-1f32a51e-24e0-4848-9e29-14127a9a6d9a 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 1643649d-2f42-4303-bfcd-7798baec19f9] Total memory: 64172 MB, used: 512.00 MB
openstack_abnormal.log:17166  nova-compute.log.2017-05-14_21:56:26 2017-05-14 21:46:48.624 2931 INFO nova.compute.claims [req-1f32a51e-24e0-4848-9e29-14127a9a6d9a 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 1643649d-2f42-4303-bfcd-7798baec19f9] memory limit: 96258.00 MB, free: 95746.00 MB
openstack_abnormal.log:17234  nova-compute.log.2017-05-14_21:56:26 2017-05-14 21:47:20.593 2931 INFO nova.compute.manage … -9e29-14127a9a6d9a 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 1643649d-2f42-4303-bfcd-7798baec19f9] Took 31.27 seconds to spawn the instance on the hypervisor.
openstack_abnormal.log:17237  nova-compute.log.2017-05-14_21:56:26 2017-05-14 21:47:20.726 2931 INFO nova.compute.manager [req-1f32a51e-24e0-4848-9e29-14127a9a6d9a 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 1643649d-2f42-4303-bfcd-7798baec19f9] Took 32.12 seconds to build instance.
openstack_abnormal.log:17281  nova-compute.log.2017-05-14_21:56:26 2017-05-14 21:47:43.028 2931 INFO nova.compute.manager [-] [instance: 1643649d-2f42-4303-bfcd-7798baec19f9] VM Stopped (Lifecycle Event)
```

### A-0004 · high · nova-compute · 2017-05-14 21:40:00 → 2017-05-14 21:50:00

- **D1**: p95_latency_ms 3.165e+04 vs baseline 2.106e+04 (z 10.1)

Evidence (file:line):

```text
openstack_abnormal.log:16728  nova-compute.log.2017-05-14_21:56:26 2017-05-14 21:43:33.762 2931 INFO nova.compute.manage … -8438-ceb520b5a8c2 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: a445709b-6ad0-40ec-8860-bec60b6ca0c2] Took 50.72 seconds to spawn the instance on the hypervisor.
openstack_abnormal.log:16731  nova-compute.log.2017-05-14_21:56:26 2017-05-14 21:43:33.901 2931 INFO nova.compute.manager [req-5b5b0c22-ccce-41fc-8438-ceb520b5a8c2 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: a445709b-6ad0-40ec-8860-bec60b6ca0c2] Took 51.59 seconds to build instance.
openstack_abnormal.log:16935  nova-compute.log.2017-05-14_21:56:26 2017-05-14 21:45:04.509 2931 INFO nova.compute.manage … -8f0f-8321342ef004 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: d7d68893-c44f-4e7c-8d4b-0e7801d62776] Took 26.69 seconds to spawn the instance on the hypervisor.
openstack_abnormal.log:16938  nova-compute.log.2017-05-14_21:56:26 2017-05-14 21:45:04.641 2931 INFO nova.compute.manager [req-f9361a00-2b5e-4384-8f0f-8321342ef004 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: d7d68893-c44f-4e7c-8d4b-0e7801d62776] Took 27.61 seconds to build instance.
openstack_abnormal.log:17234  nova-compute.log.2017-05-14_21:56:26 2017-05-14 21:47:20.593 2931 INFO nova.compute.manage … -9e29-14127a9a6d9a 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 1643649d-2f42-4303-bfcd-7798baec19f9] Took 31.27 seconds to spawn the instance on the hypervisor.
openstack_abnormal.log:17237  nova-compute.log.2017-05-14_21:56:26 2017-05-14 21:47:20.726 2931 INFO nova.compute.manager [req-1f32a51e-24e0-4848-9e29-14127a9a6d9a 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 1643649d-2f42-4303-bfcd-7798baec19f9] Took 32.12 seconds to build instance.
```

### A-0003 · medium · nova-compute · 2017-05-14 21:08:40 → 2017-05-14 21:09:33

Session: `ae651dff-c7ad-43d6-ac96-bbcd820ccca8`

- **D1**: max_latency_ms 3.032e+04 vs baseline 2.054e+04 (z 9.5)

Evidence (file:line):

```text
openstack_abnormal.log:12024  nova-compute.log.2017-05-14_21:27:09 2017-05-14 21:08:40.907 2931 INFO nova.compute.claims … 34-98c5-c48af9cfb809 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: ae651dff-c7ad-43d6-ac96-bbcd820ccca8] Attempting claim: memory 2048 MB, disk 20 GB, vcpus 1 CPU
openstack_abnormal.log:12025  nova-compute.log.2017-05-14_21:27:09 2017-05-14 21:08:40.908 2931 INFO nova.compute.claims [req-16d20912-7091-4f34-98c5-c48af9cfb809 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: ae651dff-c7ad-43d6-ac96-bbcd820ccca8] Total memory: 64172 MB, used: 512.00 MB
openstack_abnormal.log:12026  nova-compute.log.2017-05-14_21:27:09 2017-05-14 21:08:40.908 2931 INFO nova.compute.claims [req-16d20912-7091-4f34-98c5-c48af9cfb809 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: ae651dff-c7ad-43d6-ac96-bbcd820ccca8] memory limit: 96258.00 MB, free: 95746.00 MB
openstack_abnormal.log:12086  nova-compute.log.2017-05-14_21:27:09 2017-05-14 21:09:11.081 2931 INFO nova.compute.manage … -98c5-c48af9cfb809 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: ae651dff-c7ad-43d6-ac96-bbcd820ccca8] Took 29.46 seconds to spawn the instance on the hypervisor.
openstack_abnormal.log:12089  nova-compute.log.2017-05-14_21:27:09 2017-05-14 21:09:11.213 2931 INFO nova.compute.manager [req-16d20912-7091-4f34-98c5-c48af9cfb809 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: ae651dff-c7ad-43d6-ac96-bbcd820ccca8] Took 30.32 seconds to build instance.
openstack_abnormal.log:12138  nova-compute.log.2017-05-14_21:27:09 2017-05-14 21:09:33.816 2931 INFO nova.compute.manager [-] [instance: ae651dff-c7ad-43d6-ac96-bbcd820ccca8] VM Stopped (Lifecycle Event)
```

## Early-warning signals

The first confirmed anomaly of each service in the timeline, i.e. the earliest point where its behaviour left the baseline:

| service | first anomaly | at | signal | detectors |
|---|---|---|---|---|
| nova-compute | A-0001 | 2017-05-14 21:00:00 | p95_latency_ms 2.976e+04 vs baseline 2.106e+04 (z 8.3) | D1 |


## Affected services

| service | anomalies | first | last |
|---|---|---|---|
| nova-compute | 8 | 2017-05-14 21:00:00 | 2017-05-16 16:30:00 |


## Volume spikes classified as normal (S5)

_none_

## Incidents (Correlation Agent)

Anomalies close in time are linked when they share a service, a request/instance/block id in their evidence, or a dependency learned from shared request ids. Root-cause candidate = earliest anomalous component.

| id | start | title | root cause | confidence | anomalies | review |
|---|---|---|---|---|---|---|
| I-001 | 2017-05-14 21:00:00 | latency rise in nova-compute | nova-compute | 0.8 | 3 | no |
| I-002 | 2017-05-14 21:40:00 | latency rise in nova-compute | nova-compute | 0.9 | 4 | no |
| I-003 | 2017-05-16 16:30:00 | error spike in nova-compute | nova-compute | 0.55 | 1 | yes |


### I-001: latency rise in nova-compute · root cause **nova-compute** · confidence 0.80

I-001 latency rise in nova-compute. It started at 2017-05-14 21:00:00 in nova-compute with A-0001 (p95_latency_ms 2.976e+04 vs baseline 2.106e+04 (z 8.3)). 3 anomalies until 2017-05-14 21:10:00 across nova-compute. Root-cause candidate: nova-compute, the earliest anomalous component; confidence 0.80 (3 anomalies; 1 link(s) by shared request/instance/block ids). Learned dependency order: nova-api → nova-compute.

Context (from the evidence lines): components: ["nova.compute.claims (14)", "nova.compute.manager (11)", "nova.virt.libvirt.imagecache (1)"]; hosts: not found in the evidence lines; instances: {"count": 5, "examples": ["544fd51c-4edc-4780-baae-ba1d80a0acfc", "95bcbad0-0f31-4cfe-a4cb-c41a24c03d87", "9c06017f-fd04-47f4-9c83-7bf35b6d5e9b", "ae651dff-c7ad-43d6-ac96-bbcd820ccca8", "f15c5e04-169c-4484-8041-c4d4d86a7d2b"]}; requests: 6; versions: not found in the evidence lines; environment: not found in the evidence lines; dependencies: ["nova-api \u2192 nova-compute (4129 shared requests)"]

| time | anomaly | service | severity | signal | first line |
|---|---|---|---|---|---|
| 2017-05-14 21:00:00 | A-0001 | nova-compute | medium | p95_latency_ms 2.976e+04 vs baseline 2.106e+04 (z 8.3) | openstack_abnormal.log:11983 |
| 2017-05-14 21:07:37 | A-0002 | nova-compute | high | max_latency_ms 4.281e+04 vs baseline 2.054e+04 (z 21.7) | openstack_abnormal.log:11983 |
| 2017-05-14 21:08:40 | A-0003 | nova-compute | medium | max_latency_ms 3.032e+04 vs baseline 2.054e+04 (z 9.5) | openstack_abnormal.log:12089 |


### I-002: latency rise in nova-compute · root cause **nova-compute** · confidence 0.90

I-002 latency rise in nova-compute. It started at 2017-05-14 21:40:00 in nova-compute with A-0004 (p95_latency_ms 3.165e+04 vs baseline 2.106e+04 (z 10.1)). 4 anomalies until 2017-05-14 21:50:00 across nova-compute. Root-cause candidate: nova-compute, the earliest anomalous component; confidence 0.90 (4 anomalies; 2 link(s) by shared request/instance/block ids). Learned dependency order: nova-api → nova-compute.

Context (from the evidence lines): components: ["nova.compute.claims (21)", "nova.compute.manager (10)", "nova.virt.libvirt.imagecache (3)"]; hosts: not found in the evidence lines; instances: {"count": 4, "examples": ["1643649d-2f42-4303-bfcd-7798baec19f9", "9f9aa39d-178d-4d17-9d1a-9632f2f33055", "a445709b-6ad0-40ec-8860-bec60b6ca0c2", "d7d68893-c44f-4e7c-8d4b-0e7801d62776"]}; requests: 5; versions: not found in the evidence lines; environment: not found in the evidence lines; dependencies: ["nova-api \u2192 nova-compute (4129 shared requests)"]

| time | anomaly | service | severity | signal | first line |
|---|---|---|---|---|---|
| 2017-05-14 21:40:00 | A-0004 | nova-compute | high | p95_latency_ms 3.165e+04 vs baseline 2.106e+04 (z 10.1) | openstack_abnormal.log:16731 |
| 2017-05-14 21:42:42 | A-0005 | nova-compute | high | max_latency_ms 5.159e+04 vs baseline 2.054e+04 (z 30.2) | openstack_abnormal.log:16731 |
| 2017-05-14 21:44:37 | A-0006 | nova-compute | medium | max_latency_ms 2.761e+04 vs baseline 2.054e+04 (z 6.9) | openstack_abnormal.log:16938 |
| 2017-05-14 21:46:48 | A-0007 | nova-compute | high | max_latency_ms 3.212e+04 vs baseline 2.054e+04 (z 11.3) | openstack_abnormal.log:17237 |


### I-003: error spike in nova-compute · root cause **nova-compute** · confidence 0.55 · needs human review

I-003 error spike in nova-compute. It started at 2017-05-16 16:30:00 in nova-compute with A-0008 (error_rate 0.0375 vs baseline 0 (z 3.8)). 1 anomaly until 2017-05-16 16:40:00 across nova-compute. Root-cause candidate: nova-compute, the earliest anomalous component; confidence 0.55 (1 anomaly; start times refined by zoom (150 s windows)). Zoom (150 s windows): nova-compute's first abnormal line at 2017-05-16 16:30:35.360000 (openstack_normal2.log:10142, a real ERROR line). Learned dependency order: nova-api → nova-compute. Needs human review: little supporting evidence.

Context (from the evidence lines): components: ["oslo_service.periodic_task (10)"]; hosts: not found in the evidence lines; instances: not found in the evidence lines; requests: 1; versions: not found in the evidence lines; environment: not found in the evidence lines; dependencies: ["nova-api \u2192 nova-compute (4129 shared requests)"]

| time | anomaly | service | severity | signal | first line |
|---|---|---|---|---|---|
| 2017-05-16 16:30:00 | A-0008 | nova-compute | medium | error_rate 0.0375 vs baseline 0 (z 3.8) | openstack_normal2.log:10142 |


## Predictions and recommended actions (Prediction Agent)

Risk 0–100 = recent anomalies (max 50) + persistence (20) + rising trend towards the alarm level (20) + precursor templates (10) + spread across services (10). High ≥ 70, Medium 40–69, Low < 40. We recommend; a human approves every action.

| id | service | as of | risk | score | risk pattern | top action |
|---|---|---|---|---|---|---|
| P-001 | nova-compute | 2017-05-14 21:10:00 | H | 73.3 | increasing latency, resource saturation | Scale out the service and check its slowest dependency |
| P-002 | nova-compute | 2017-05-14 21:50:00 | M | 61.7 | increasing latency, resource saturation | Scale out the service and check its slowest dependency |
| P-003 | nova-compute | 2017-05-16 16:40:00 | L | 23.3 | error spike | Check the service's newest error lines and roll back its latest change |
| P-004 | nova-api | 2017-05-17 12:10:00 | L | 5 | increasing latency | Scale out the service and check its slowest dependency |
| P-005 | nova-compute | 2017-05-17 12:10:00 | L | 5 | increasing latency | Scale out the service and check its slowest dependency |
| P-006 | nova-scheduler | 2017-05-17 12:10:00 | L | 0 | - | No action needed; keep watching the trends |


### P-001 · nova-compute · H

nova-compute: High risk (score 73.3) as of 2017-05-14 21:10:00 (just after I-001). Risk pattern: increasing latency, resource saturation. Why: recent anomalies +50: 3 in the last 6 windows: A-0001 (medium), A-0002 (high), A-0003 (medium); persistence +3.3: 1 of the last 6 windows anomalous; trend +20: disk_pct rising 35.05/h towards its alarm level 198.9 (now 120, R² 0.57). Time to alarm level: 94–240 min (medium confidence). What next: 1) Scale out the service and check its slowest dependency (confidence 0.50, impact: brings response time back to baseline, recovery: 5-15 min); 2) Free disk space and rotate logs (confidence 0.70, impact: restores writes, recovery: 10-30 min). We recommend; a human approves every action.

### P-002 · nova-compute · M

nova-compute: Medium risk (score 61.7) as of 2017-05-14 21:50:00 (just after I-002). Risk pattern: increasing latency, resource saturation. Why: recent anomalies +50: 7 in the last 6 windows: A-0001 (medium), A-0002 (high), A-0003 (medium), A-0004 (high), A-0005 (high), A-0006 (medium), A-0007 (high); persistence +6.7: 2 of the last 6 windows anomalous; trend +5: vcpu_pct rising 1.357/h towards its alarm level 9.324 (now 6.25, R² 0.34, low confidence). Time to alarm level: 80–456 min (low confidence). What next: 1) Scale out the service and check its slowest dependency (confidence 0.50, impact: brings response time back to baseline, recovery: 5-15 min); 2) Scale out the service or move load to less busy hosts (confidence 0.60, impact: brings CPU and response time back to baseline, recovery: 5-15 min). We recommend; a human approves every action.

## End to end: one incident from the first signal to the recommended action

This answers the Day 2 checkpoint: *correlate, predict and recommend with clear evidence*.

**Agents in this run:** log_analysis (9079 ms) → correlation (122 ms) → zoom (10 ms) → correlation (97 ms) → prediction (58 ms) → advisor (19 ms)

1. **Log Analysis Agent** flagged A-0001 in nova-compute at 2017-05-14 21:00:00: p95_latency_ms 2.976e+04 vs baseline 2.106e+04 (z 8.3) (detectors: D1).

```text
openstack_abnormal.log:11980  nova-compute.log.2017-05-14_21:27:09 2017-05-14 21:08:19.736 2931 INFO nova.compute.manage … -a0c8-83fba00530b6 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 544fd51c-4edc-4780-baae-ba1d80a0acfc] Took 41.81 seconds to spawn the instance on the hypervisor.
openstack_abnormal.log:11983  nova-compute.log.2017-05-14_21:27:09 2017-05-14 21:08:19.900 2931 INFO nova.compute.manager [req-d6143bd4-9784-4e95-a0c8-83fba00530b6 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: 544fd51c-4edc-4780-baae-ba1d80a0acfc] Took 42.81 seconds to build instance.
openstack_abnormal.log:12089  nova-compute.log.2017-05-14_21:27:09 2017-05-14 21:09:11.213 2931 INFO nova.compute.manager [req-16d20912-7091-4f34-98c5-c48af9cfb809 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9335e4c35a9e - - -] [instance: ae651dff-c7ad-43d6-ac96-bbcd820ccca8] Took 30.32 seconds to build instance.
```

2. **Correlation Agent** linked 3 anomalies into I-001 (latency rise in nova-compute) and named **nova-compute** as the root-cause candidate, confidence 0.80. Context: {"components": ["nova.compute.claims (14)", "nova.compute.manager (11)", "nova.virt.libvirt.imagecache (1)"], "instances": {"count": 5, "examples": ["544fd51c-4edc-4780-baae-ba1d80a0acfc", "95bcbad0-0f31-4cfe-a4cb-c41a24c03d87", "9c06017f-fd04-47f4-9c83-7bf35b6d5e9b", "ae651dff-c7ad-43d6-ac96-bbcd820ccca8", "f15c5e04-169c-4484-8041-c4d4d86a7d2b"]}, "dependencies": ["nova-api \u2192 nova-compute (4129 shared requests)"]}.

3. **Prediction Agent** rated nova-compute **High** (score 73.3, P-001).

nova-compute: High risk (score 73.3) as of 2017-05-14 21:10:00 (just after I-001). Risk pattern: increasing latency, resource saturation. Why: recent anomalies +50: 3 in the last 6 windows: A-0001 (medium), A-0002 (high), A-0003 (medium); persistence +3.3: 1 of the last 6 windows anomalous; trend +20: disk_pct rising 35.05/h towards its alarm level 198.9 (now 120, R² 0.57). Time to alarm level: 94–240 min (medium confidence). What next: 1) Scale out the service and check its slowest dependency (confidence 0.50, impact: brings response time back to baseline, recovery: 5-15 min); 2) Free disk space and rotate logs (confidence 0.70, impact: restores writes, recovery: 10-30 min). We recommend; a human approves every action.

4. **Recommended actions** (we recommend; a human approves and runs them):

| action | confidence | impact | recovery time |
|---|---|---|---|
| Scale out the service and check its slowest dependency | 0.5 | brings response time back to baseline | 5-15 min |
| Free disk space and rotate logs | 0.7 | restores writes | 10-30 min |


5. **Advisor Agent**, asked *"What should I do about nova-compute?"*: For nova-compute (High risk, score 73, as of 2017-05-14 21:10:00): 1) Scale out the service and check its slowest dependency (confidence 0.50, impact: brings response time back to baseline, recovery: 5-15 min); 2) Free disk space and rotate logs (confidence 0.70, impact: restores writes, recovery: 10-30 min). I recommend; a human approves and runs any action.

## Linking keys and metrics in these logs

- Keys that link events across services: 90,406 request ids, 2,069 instance ids, 0 block ids.
- Services with confirmed anomalies: nova-compute.
- Metrics present for trends: p95_latency_ms, ram_pct, disk_pct, vcpu_pct.

## Charts

![anomalies_timeline.png](charts/anomalies_timeline.png)
![signals_with_anomalies.png](charts/signals_with_anomalies.png)
