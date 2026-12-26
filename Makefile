.PHONY: check backend frontend

check: backend frontend

backend:
	python -m pip check
	python -m unittest discover -s tests -v

frontend:
	npm --prefix frontend test
	npm --prefix frontend run typecheck
	npm --prefix frontend run lint
	npm --prefix frontend run build
