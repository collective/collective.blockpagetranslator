# A local Zope instance to run machine translation end to end before a site
# does: the sweep, saves side by side, and two sweeps at once.
#
#   make dev-instance   # once: the instance, in var/dev
#   make dev-seed       # the site: English and French, 30 pages, the stub
#   make dev-start      # the web server, with the sweep's token
#   make dev-check      # in another terminal, while it runs
#
# See dev/check.py for what is checked.

DEV := $(CURDIR)/var/dev
PORT := 18081
VENV := $(CURDIR)/.venv
TOKEN := dev-token

.PHONY: dev-instance dev-seed dev-start dev-check dev-clean

dev-instance:
	mkdir -p $(DEV)
	sed -e 's#@DEV@#$(DEV)#g' -e 's#@PORT@#$(PORT)#g' dev/instance.yaml.in > $(DEV)/instance.yaml
	uvx cookiecutter -f --no-input --config-file $(DEV)/instance.yaml gh:plone/cookiecutter-zope-instance -o $(DEV)

dev-seed:
	$(VENV)/bin/zconsole run $(DEV)/instance/etc/zope.conf dev/seed.py

dev-start:
	BLOCKPAGETRANSLATOR_SWEEP_TOKEN=$(TOKEN) \
		$(VENV)/bin/runwsgi -v $(DEV)/instance/etc/zope.ini 2>&1 | tee $(DEV)/instance.log

dev-check:
	$(VENV)/bin/python dev/check.py http://localhost:$(PORT)/Plone $(DEV)/instance.log $(TOKEN)

dev-clean:
	rm -rf $(DEV)
