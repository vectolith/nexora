from nexora.scheduler import sweep_once
def test_scheduler_module_exposes_durable_sweep(): assert callable(sweep_once)
