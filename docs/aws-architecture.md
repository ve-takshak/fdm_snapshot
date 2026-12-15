# Screenshot platform: AWS architecture (draft)

Status: draft for discussion. Cost and sizing figures are rough estimates and must be checked (AWS Pricing Calculator, and a measurement after the first 10-15 providers).

## 1. Goal

- 100+ providers, each captured 1-2 times a day.
- A run takes about 30-60 minutes per provider with 2 browsers.
- Later: screenshot comparison and OCR/text checks.
- Development is on Windows; the server is Linux.

## 2. Overview

```
EventBridge Scheduler (cron, Europe/London) --+
Web app "Run" button -------------------------+--> SQS queue (one message per provider run)
                                                        |
                                    ECS on Fargate (Spot): capture workers
                                    Docker image: Python + Playwright + Chrome
                                                        |
                                  +---------------------+---------------------+
                                  |                                           |
                         S3: screenshots + manifests            RDS PostgreSQL: providers, URLs,
                                  |                             runs, screenshots, settings
                                  +------------------+------------------------+
                                                     |
                                   second queue --> comparison / OCR workers
                                                     |
                                   Web app (small always-on service, with login)
```

## 3. Components

| Part | Service | Role |
|---|---|---|
| Scheduler | EventBridge Scheduler | Adds a job to the queue at set times. Managed by AWS, no server. |
| Job list | SQS | Holds waiting jobs, hands each to one worker, returns a job to the list if its worker dies. |
| Workers | ECS on Fargate Spot (later: ECS on EC2) | ECS starts and stops containers; Fargate supplies the compute. Each worker runs one provider run. |
| Image | Docker image in ECR | Python, Playwright, Chrome, fonts and the code. Every worker runs the same image. |
| Database | RDS PostgreSQL | Replaces SQLite, which cannot be shared between machines. |
| Files | S3 with lifecycle rules | Screenshots. Older ones move to cheaper storage, then expire. |
| Web app | Small EC2 or Fargate service | The existing Flask UI, behind a login (it has none today). |
| Monitoring | CloudWatch | Alarms: failed run, missed schedule, blocked site, sudden drop in screenshot count. |

ECS is the manager; Fargate and EC2 are the two places it can run containers. Docker is required for ECS, so the image comes first.

## 4. Sizing (estimate)

Measured locally: one browser uses about 2 GB of memory and 1.4 CPU cores (single short sample).

- Plan for 2 vCPU and 2-3 GB per browser. One worker (2 browsers) = 4 vCPU, 8 GB.
- One round of 100 providers = 50-100 hours of run time.
- On c7i.2xlarge-sized capacity (8 vCPU, 16 GB, 2 providers at once) that is 25-50 server-hours per round.

| Round must finish in | Servers (c7i.2xlarge equivalent) | Providers at once |
|---|---|---|
| 2 hours | 13-25 | 26-50 |
| 4 hours | 7-13 | 14-26 |
| 8 hours | 4-7 | 8-14 |
| 12 hours | 3-5 | 6-10 |

Add about 20% for reruns and slow sites. AWS limits total vCPUs per account, so request an increase early.

### Rough monthly capture compute

| Runs per day | Server-hours per month | Normal price | Spot price |
|---|---|---|---|
| Once | 750-1,500 | $320-630 | $110-300 |
| Twice | 1,500-3,000 | $630-1,260 | $230-600 |

Not included: web app, database, storage, network, OCR.

### Storage

Typical run: 80-200 MB (Tesco, EE). Tapo: about 1.9 GB. At 200 MB a run that is about 20 GB a day for one round, 40 GB for two. Decide retention, and test WebP.

## 5. Comparison and OCR

- Save the page text (from Playwright) with each screenshot. This is cheaper and more accurate than OCR for prices and offers.
- Compare images first; run OCR only for text inside banners and images.
- Run these in separate workers, started by a second queue after a capture run finishes.

## 6. Code changes needed

1. Move runs from Flask background threads into a worker (`worker.py`) that reads the queue.
2. SQLite to PostgreSQL.
3. Screenshots written to and served from S3.
4. Cancel flags and progress kept in the database.
5. Dockerfile for the worker (Linux, Chrome, fonts).
6. Login for the web app.

## 7. Delivery order

1. Docker image; run it locally on Windows, then on one EC2.
2. Pilot (4 providers): one EC2 with Docker, cron for the schedule.
3. Add S3 and RDS.
4. Add SQS and EventBridge Scheduler, then ECS on Fargate, once several providers run.
5. Comparison and OCR workers.

## 8. Risks and checks

- **Blocking:** sites may block AWS addresses. Test from AWS before building the rest.
- **Linux differences:** fonts, the Windows user agent used for EE, Vodafone PDF downloads (certificates).
- **Scale-down:** ECS can stop a task that is still running. Use task scale-in protection or one task per job.
- **Spot:** AWS can take capacity back with 2 minutes' notice. An interrupted run returns to the queue and restarts.
- **Chrome in containers:** may need `--disable-dev-shm-usage`.
- **Provider effort:** each provider has custom capture code (about 15,000 lines for four). Onboarding 100+ is the largest piece of work.
- **Chrome vs Chromium:** start with Chrome (current setting). Try Chromium headless shell per provider later; it is lighter but easier for sites to detect.

## 9. Decisions needed

- Time window for a round (for example, results ready by 10:00).
- Runs per day per provider.
- Screenshot retention period.
- AWS account, region (London proposed) and who owns each part.
- Whether the AWS-only policy allows the external connectivity (proxy/VPN) that blocked sites may need.
