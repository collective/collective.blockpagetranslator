# A local Zope cluster to run machine translation end to end before a site
# does: two web servers on one database (ZEO), each running the sweep's chain,
# saves side by side on both.
#
#   make dev-instance   # once: two instances, in var/cluster
#   make dev-run        # ZEO, a fresh site (English and French, 30 pages,
#                       # the stub), and the two web servers, in the background
#   make dev-check      # what dev/check.py checks
#   make dev-import     # an import, then a chain (dev/check_import.py)
#   make dev-storm MODE=on|off  # by hand, on a fresh dev-run: 20 saves at
#                       # once, counts failed saves (a measurement)
#   make dev-stop       # stops what dev-run started
#
# By hand, before a deploy: timing across processes isn't a CI gate; the
# logic each check rests on has a unit test (tests/).
#
# Logs and pids are in var/cluster. To start again from nothing: dev-stop, then
# delete var/cluster.

DEV := $(CURDIR)/var/cluster
VENV := $(CURDIR)/.venv
ZEOPORT := 18100
PORTS := 18081 18082
# The sweep's chain (chain.py): each server sends its batches to the first.
CHAIN_URL := http://localhost:18081
CHAIN_SECRET := dev-chain-secret

.PHONY: dev-instance dev-run dev-check dev-import dev-storm dev-stop

dev-instance:
	uv pip install -q --python $(VENV)/bin/python -e '.[test,dev]'
	mkdir -p $(DEV)/blobs
	sed -e 's#@DEV@#$(DEV)#g' -e 's#@ZEOPORT@#$(ZEOPORT)#g' dev/zeo.conf.in > $(DEV)/zeo.conf
	for port in $(PORTS); do \
		sed -e 's#@DEV@#$(DEV)#g' -e "s#@PORT@#$$port#g" -e 's#@ZEOPORT@#$(ZEOPORT)#g' \
			dev/instance.yaml.in > $(DEV)/instance-$$port.yaml && \
		uvx cookiecutter -f --no-input --config-file $(DEV)/instance-$$port.yaml \
			gh:plone/cookiecutter-zope-instance -o $(DEV)/$$port ; \
	done

dev-run:
	$(VENV)/bin/runzeo -C $(DEV)/zeo.conf > $(DEV)/zeo.log 2>&1 & echo $$! > $(DEV)/zeo.pid
	sleep 3
	$(VENV)/bin/zconsole run $(DEV)/18081/instance/etc/zope.conf dev/seed.py
	for port in $(PORTS); do \
		BLOCKPAGETRANSLATOR_CHAIN_URL=$(CHAIN_URL) BLOCKPAGETRANSLATOR_CHAIN_SECRET=$(CHAIN_SECRET) \
			$(VENV)/bin/runwsgi -v $(DEV)/$$port/instance/etc/zope.ini > $(DEV)/$$port.log 2>&1 & echo $$! > $(DEV)/$$port.pid ; \
	done
	for port in $(PORTS); do \
		for i in $$(seq 60); do curl -s -o /dev/null -u admin:admin http://localhost:$$port/Plone/++api++ && break; sleep 2; done ; \
	done

dev-check:
	$(VENV)/bin/python dev/check.py $(DEV) $(PORTS)

# An import, as a site's script makes one, while the web servers run:
# MODE=off turns machine translation off first (the safe order), MODE=on
# leaves it on. What dev/check_import.py checks.
MODE := off
dev-import:
	$(VENV)/bin/zconsole run $(DEV)/18081/instance/etc/zope.conf dev/import.py translator=$(MODE) | tee $(DEV)/import.out
	BLOCKPAGETRANSLATOR_CHAIN_URL=$(CHAIN_URL) BLOCKPAGETRANSLATOR_CHAIN_SECRET=$(CHAIN_SECRET) \
		$(VENV)/bin/python -m collective.blockpagetranslator.chain Plone
	$(VENV)/bin/python dev/check_import.py $(DEV) "$$(grep IMPORTED $(DEV)/import.out)" $(PORTS)

dev-storm:
	$(VENV)/bin/python dev/storm.py $(MODE) $(PORTS)

dev-stop:
	for name in $(PORTS) zeo; do \
		if [ -f $(DEV)/$$name.pid ]; then kill $$(cat $(DEV)/$$name.pid) 2>/dev/null; fi ; \
	done; true
