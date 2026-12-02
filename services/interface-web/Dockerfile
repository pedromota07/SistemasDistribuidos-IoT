# Etapa 1: build estático com as dependências travadas no package-lock.json.
FROM node:22.11.0-alpine3.20 AS construcao
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY tsconfig.json vite.config.ts tailwind.config.js postcss.config.js index.html ./
COPY src ./src
RUN npx tsc -p tsconfig.json --noEmit && npx vite build

# Etapa 2: Nginx sem privilégios (porta 8080, usuário 101), somente arquivos estáticos e proxy.
FROM nginxinc/nginx-unprivileged:1.27.3-alpine
COPY nginx/interface-web.conf /etc/nginx/conf.d/default.conf
COPY --from=construcao /app/dist /usr/share/nginx/html
EXPOSE 8080
