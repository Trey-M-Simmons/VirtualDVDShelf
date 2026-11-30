FROM python:3.11-slim

WORKDIR /app
COPY Backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY Backend/main.py Backend/database.py Backend/models.py ./
COPY Backend/routes/ ./routes/

EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
