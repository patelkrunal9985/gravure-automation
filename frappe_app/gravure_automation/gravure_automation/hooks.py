app_name = "gravure_automation"
app_title = "Gravure Automation"
app_publisher = "Kreativ Gravures"
app_description = "Gravure job intake, NAS folder automation and prepress orchestration"
app_email = "ops@kreativgravures.com"
app_license = "MIT"

after_install = "gravure_automation.install.after_install"

# Masters, workflow, settings and client scripts are seeded idempotently by
# gravure_automation/install.py from data/setup.json.
fixtures = []
