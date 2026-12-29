.DEFAULT_GOAL := help
.PHONY: help check check-docs

help: ## List the available commands
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-12s %s\n", $$1, $$2}'

check: ## Run every local check at once
	hack/check-all.sh

check-docs: ## Run only the documentation checks
	hack/check-all.sh --only docs
