# NEXORA product design specification
Included dashboard is a responsive frontend prototype. Sample metrics/VM rows are illustrative; no backend is connected.

## Product areas
Overview: fleet health, instances, compute, storage, transfer and events. Compute: VM list, create flow (region, image, size, SSH key, network, boot disk), lifecycle actions, console and event history. Storage: volumes, snapshots, attachment, capacity, encryption and retention. Network: VPCs, subnets, firewalls, IPs, traffic and routing. Usage: compute-hours, storage, transfer, date range and export. API keys: label, scope, creation/last-used/expiry metadata, one-time secret reveal, rotate and revoke. Settings: account, teams, roles, MFA, audit and notifications.

## States and safety
Loading uses skeletons with stable geometry. Empty states explain why and offer one next step. Errors preserve input and show request IDs when available. Success states confirm the result. Destructive actions identify the resource and impact; require stronger confirmation for irreversible operations. Provisioning is asynchronous: expose queued/provisioning/running/failed/deleting states and operation IDs. API secrets are revealed once only. Audit key lifecycle actions. No mock control should be represented as a connected backend operation.
