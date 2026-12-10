from managed_deepagents import define_schedule

schedule = define_schedule(
    cron="0 8 * * 1-5",
    timezone="America/New_York",
    prompt="Write today's research digest for the topics you follow.",
)
