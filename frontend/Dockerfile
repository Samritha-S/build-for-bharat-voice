# ---- Stage 1: Prepare static assets ----
FROM alpine:3.21.2 AS assets

WORKDIR /assets
COPY public/ ./public/

# ---- Stage 2: Minimal Nginx runtime ----
FROM nginx:1.27.3-alpine AS runtime

# Remove default Nginx config and static welcome page
RUN rm -rf /usr/share/nginx/html/* /etc/nginx/conf.d/default.conf

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=assets /assets/public/ /usr/share/nginx/html/

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]
