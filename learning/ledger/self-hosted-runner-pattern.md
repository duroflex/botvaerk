---
id: self-hosted-runner-pattern
role: devsecops, qa
area: runner, ci
files: .github/workflows
failure_type: runner-queue
status: proposed
usefulness: 0
date: 2026-12-12
occurrences: 1
---
Problem: Self-hosted runners stalled or queued: the listener died after host sleep, cold runners started slowly, every change rebuilt Docker images, and queue depth was misread from started_at.
Change: Run a listener watchdog that restarts after host sleep, keep runners warm, path-filter Docker builds, write the registry cache only from trusted branches, and count the queue by runner_name, not started_at.
Expected effect: Lower lead time and fewer stuck runs.
