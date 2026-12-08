"""The Order-first flow: `engine` runs ensure-steps with check/act/verify, retries and the audit log;
`ensure` defines the brief's stages 1-5 as ensure-steps over a `driver.Driver` (live: fakturama.driver,
in memory: `fake`)."""
