.PHONY: up down logs ps test smoke

up:      ## Sobe todos os serviços
	docker compose up -d --build

down:    ## Para os serviços, sem apagar os dados
	docker compose down

ps:      ## Mostra o estado dos serviços
	docker compose ps

logs:    ## Acompanha os logs do Airflow
	docker compose logs -f airflow-scheduler airflow-dag-processor

test:    ## Testes unitários, de integração e de importação das DAGs
	docker compose run --rm testes

smoke:   ## Executa os cenários do simulador pelo Airflow
	./scripts/smoke_test.sh
