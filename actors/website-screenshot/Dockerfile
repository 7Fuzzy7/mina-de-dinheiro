# Imagem só com Chrome/Chromium (a apify/actor-python-playwright traz também
# Firefox e WebKit). Objetivo: imagem menor e partida a frio mais curta, que
# hoje leva ~17 s de "Pulling container image" numa execução de ~20 s.
FROM apify/actor-python-playwright-chrome:3.12
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . ./
CMD ["python", "-m", "src"]
