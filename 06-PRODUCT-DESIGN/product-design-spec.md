# NEXORA product console
## Information architecture
Overview; Compute (VM list, detail, lifecycle); Storage (volumes, snapshots); Network; Usage; API keys; Settings.
## Interaction principles
Show resource state, region, plan, key metrics and recent activity. Destructive actions require explicit confirmation. Long-running operations expose pending/running/succeeded/failed states and recoverable errors. Empty states explain the next useful action.
## Data integrity
Prototype figures and resources are illustrative only. Production UI must bind to live API responses, expose timestamps and units, and distinguish unavailable data from zero.
## Responsive behaviour
Persistent desktop navigation; compact scrollable navigation on mobile. Tables scroll horizontally or convert to labelled cards. Preserve keyboard focus and visible state labels.