FROM python:3.11-slim@sha256:07d4824036af339fa1b6ef769cc99d9c10a141769538b52b3b597c84f7a7b535
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /workspace
COPY services/auth-api/requirements.txt /requirements/auth.txt
COPY services/camera-producer/requirements.txt /requirements/camera.txt
COPY infra/validation/requirements.txt /requirements/infra.txt
COPY infra/validation/constraints.txt /requirements/constraints.txt
RUN pip install --no-cache-dir -c /requirements/constraints.txt -r /requirements/auth.txt -r /requirements/camera.txt -r /requirements/infra.txt && pip check
COPY services ./services
COPY tests ./tests
COPY scripts ./scripts
COPY docker-compose.yml .env.example ./
COPY infra/validation/test_integracao_usuarios.py infra/validation/test_integracao_fotografias.py infra/validation/test_integracao_analises.py ./infra/validation/
USER 10001:10001
CMD ["python", "-B", "scripts/executar_testes_unitarios.py"]
