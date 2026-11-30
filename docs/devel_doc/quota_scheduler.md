# Quota scheduler

This diagram describes the quota scheduler flow. The scheduler updates quota
state independently from request handling so API requests can enforce the
current quota limits efficiently.

![Quota scheduler](./quota_scheduler.svg)
