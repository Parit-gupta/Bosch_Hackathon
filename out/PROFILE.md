# Dataset profile: `data\raw\OpenStack`

Generated from run `20261207T114425Z-31a8` by `python -m logpulse explore`. Every number below comes from code.

## Files and parsing

- Lines (non-blank): **207,820** · events: **207,820** · stack-trace continuation lines: 0 · skipped lines/files: 1
- Parse rate: **100.00%** · lines with a timestamp: 100.00% · levels guessed from words (no level field): 0.00%
- Time range: **2017-05-14 19:39:01.445000 → 2017-05-17 12:02:35.320000** (64.4 h)

| file | format | lines | events | continuation | skipped | truncated | note |
|---|---|---|---|---|---|---|---|
| anomaly_labels.txt | skipped | 0 | 0 | 0 | 0 | 0 | label file: evaluation only, never analysed |
| openstack_abnormal.log | openstack | 18,434 | 18,434 | 0 | 0 | 0 |  |
| openstack_normal1.log | openstack | 52,312 | 52,312 | 0 | 0 | 0 |  |
| openstack_normal2.log | openstack | 137,074 | 137,074 | 0 | 0 | 0 |  |


## Services

| service | lines | share_pct | errors | error_rate_pct | warnings |
|---|---|---|---|---|---|
| nova-compute | 104,086 | 50.08 | 192 | 0.184 | 3,116 |
| nova-api | 102,868 | 49.5 | 4 | 0.004 | 2 |
| nova-scheduler | 866 | 0.42 | 0 | 0 | 0 |

## Levels

| level | lines | share_pct |
|---|---|---|
| INFO | 204,506 | 98.41 |
| WARN | 3,118 | 1.5 |
| ERROR | 194 | 0.09 |
| FATAL | 2 | 0 |

## Top 15 templates (of 59; Drain3, masking on, sim_th 0.7, depth 5)

| template_id | lines | max_level | template |
|---|---|---|---|
| T1 | 70,072 | INFO | <IP> "GET <*> HTTP/<NUM>" status: <NUM> len: <NUM> time: <NUM> |
| T14 | 20,403 | INFO | <IP>,<IP> "GET <PATH> HTTP/<NUM>" status: <NUM> len: <NUM> time: <NUM> |
| T6 | 12,043 | INFO | image <UUID> at (<PATH>): checking |
| T7 | 12,043 | INFO | image <UUID> at (<PATH>): in use: on this node <NUM> local, <NUM> on other nodes sharing this instance storage |
| T8 | 12,035 | INFO | Active base files: <PATH> |
| T3 | 10,331 | INFO | [instance: <UUID>] VM <*> (Lifecycle Event) |
| T10 | 6,194 | INFO | <IP> "POST <PATH> HTTP/<NUM>" status: <NUM> len: <NUM> time: <NUM> |
| T11 | 4,130 | INFO | [instance: <UUID>] Instance <*> successfully. |
| T12 | 4,130 | INFO | [instance: <UUID>] Took <NUM> seconds to <*> the instance on the hypervisor. |
| T28 | 4,130 | INFO | [instance: <UUID>] <*> limit not specified, defaulting to unlimited |
| T5 | 4,053 | INFO | [instance: <UUID>] During sync_power_state the instance has a pending task <*> Skip. |
| T21 | 3,059 | WARN | Unknown base file: <PATH> |
| T22 | 3,059 | INFO | Removable base files: <PATH> |
| T13 | 2,066 | INFO | [instance: <UUID>] Took <NUM> seconds to build instance. |
| T2 | 2,066 | INFO | [instance: <UUID>] Creating image |

## Top ERROR/WARN templates

ERROR and FATAL lines:

| template_id | error_lines | template |
|---|---|---|
| T42 | 64 | File "<PATH>", line <NUM>, in <*> |
| T40 | 8 | Error during ComputeManager._run_image_cache_manager_pass |
| T41 | 8 | Traceback (most recent call last): |
| T43 | 8 | task(self, context) |
| T44 | 8 | self.driver.manage_image_cache(context, filtered_instances) |
| T45 | 8 | self.image_cache_manager.update(context, all_instances) |
| T46 | 8 | self._age_and_verify_cached_images(context, all_instances, base_dir) |
| T47 | 8 | inuse_backing_images = self._list_backing_images() |
| T48 | 8 | disk_path) |
| T49 | 8 | backing_file = images.qemu_img_info(path, format).backing_file |


WARN lines:

| template_id | warn_lines | template |
|---|---|---|
| T21 | 3,059 | Unknown base file: <PATH> |
| T4 | 45 | While synchronizing instance power states, found <NUM> instances in the database and <NUM> instances on the hypervisor. |
| T38 | 12 | couldn't obtain the vcpu count from domain id: <UUID>, exception: Requested operation is not valid: cpu affinity is not supported |
| T58 | 2 | Identity response: <!DOCTYPE HTML PUBLIC "-//IETF//DTD HTML <NUM>//EN"> |

## Key events

| event | lines | how it is counted |
|---|---|---|
| errors | 196 | level ERROR or FATAL (0 of them guessed from words: these never vote in detection) |
| warnings | 3,118 | level WARN |
| restarts | 0 | restart / reboot / starting up / shutting down in the line |
| timeouts | 0 | timeout / timed out in the line |
| slow requests | 6,253 | latency ≥ 3 × the median latency |
| connection refused | 0 | connection refused / reset / unreachable |
| out of memory | 0 | out of memory / OOM |
| disk errors | 0 | no space left / disk full / I/O error |

## Baselines per service (window 600 s, 557 service-windows)

Window size is picked from the time span (about 150–400 windows, 10 s – 1 h; with long gaps, from the time that has logs). Baseline = the quietest contiguous 35 % of the timeline: **2017-05-16 13:30:00 → 2017-05-17 12:10:00**. Values are medians over baseline windows.

| service | baseline windows | volume / window | error rate | latency p50 ms | latency p95 ms | RAM % | CPU % | disk % |
|---|---|---|---|---|---|---|---|---|
| nova-api | 126 | 711.5 | 0 | 259.4 | 378 | - | - | - |
| nova-compute | 126 | 627.5 | 0 | 1.004e+04 | 2.106e+04 | 3.351 | 5 | 106.7 |
| nova-scheduler | 126 | 5 | 0 | - | - | - | - | - |


Note: disk_pct goes above 100 % because the logs report more used than physical capacity (e.g. OpenStack's `used_disk` > `phys_disk` when storage is overcommitted).

## Charts

![volume_per_service.png](charts/volume_per_service.png)
![error_rate.png](charts/error_rate.png)
![levels.png](charts/levels.png)
![top_templates.png](charts/top_templates.png)
![latency_p95.png](charts/latency_p95.png)
![ram_pct.png](charts/ram_pct.png)
![vcpu_pct.png](charts/vcpu_pct.png)
![disk_pct.png](charts/disk_pct.png)

## Early signals

### Top 3 error spikes (robust z-score of the window error rate vs the service's baseline median/MAD)

**1. nova-compute, 2017-05-16 16:30:00 → 2017-05-16 16:40:00**: 24 errors in 640 lines (error rate 0.0375 vs baseline 0.0000, z 3.8). Similar error rates in 7 baseline window(s) — a recurring pattern, not new.

```text
openstack_normal2.log:10142  nova-compute.log.1.2017-05-17_12:02:35 2017-05-16 16:30:35.360 2931 ERROR oslo_service.periodic_task [req-addc1839-2ed5-4778-b57e-5854eb7b8b09 - - - - -] Error during ComputeManager._run_image_cache_manager_pass
openstack_normal2.log:10143  nova-compute.log.1.2017-05-17_12:02:35 2017-05-16 16:30:35.360 2931 ERROR oslo_service.periodic_task Traceback (most recent call last):
openstack_normal2.log:10144  nova-compute.log.1.2017-05-17_12:02:35 2017-05-16 16:30:35.360 2931 ERROR oslo_service.periodic_task   File "/usr/lib/python2.7/dist-packages/oslo_service/periodic_task.py", line 220, in run_periodic_tasks
```

**2. nova-compute, 2017-05-17 05:20:00 → 2017-05-17 05:30:00**: 24 errors in 647 lines (error rate 0.0371 vs baseline 0.0000, z 3.7). Similar error rates in 7 baseline window(s) — a recurring pattern, not new.

```text
openstack_normal2.log:115113  nova-compute.log.1.2017-05-17_12:02:35 2017-05-17 05:24:15.342 2931 ERROR oslo_service.periodic_task [req-addc1839-2ed5-4778-b57e-5854eb7b8b09 - - - - -] Error during ComputeManager._run_image_cache_manager_pass
openstack_normal2.log:115114  nova-compute.log.1.2017-05-17_12:02:35 2017-05-17 05:24:15.342 2931 ERROR oslo_service.periodic_task Traceback (most recent call last):
openstack_normal2.log:115115  nova-compute.log.1.2017-05-17_12:02:35 2017-05-17 05:24:15.342 2931 ERROR oslo_service.periodic_task   File "/usr/lib/python2.7/dist-packages/oslo_service/periodic_task.py", line 220, in run_periodic_tasks
```

**3. nova-compute, 2017-05-16 17:40:00 → 2017-05-16 17:50:00**: 24 errors in 651 lines (error rate 0.0369 vs baseline 0.0000, z 3.7). Similar error rates in 7 baseline window(s) — a recurring pattern, not new.

```text
openstack_normal2.log:19714  nova-compute.log.1.2017-05-17_12:02:35 2017-05-16 17:41:20.577 2931 ERROR oslo_service.periodic_task [req-addc1839-2ed5-4778-b57e-5854eb7b8b09 - - - - -] Error during ComputeManager._run_image_cache_manager_pass
openstack_normal2.log:19715  nova-compute.log.1.2017-05-17_12:02:35 2017-05-16 17:41:20.577 2931 ERROR oslo_service.periodic_task Traceback (most recent call last):
openstack_normal2.log:19716  nova-compute.log.1.2017-05-17_12:02:35 2017-05-16 17:41:20.577 2931 ERROR oslo_service.periodic_task   File "/usr/lib/python2.7/dist-packages/oslo_service/periodic_task.py", line 220, in run_periodic_tasks
```

### WARN/ERROR templates that appear only late in the timeline

No WARN/ERROR template first appears in the last third of the timeline.
