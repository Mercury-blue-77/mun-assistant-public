FROM nginx:1.27-alpine

COPY default.conf.template /etc/nginx/templates/default.conf.template
COPY index.html /usr/share/nginx/html/index.html
COPY manifest.webmanifest /usr/share/nginx/html/manifest.webmanifest
COPY sw.js /usr/share/nginx/html/sw.js
COPY config.template.js /usr/share/nginx/html/config.js.template
COPY docker-entrypoint.d/30-render-config.sh /docker-entrypoint.d/30-render-config.sh

RUN chmod +x /docker-entrypoint.d/30-render-config.sh

EXPOSE 80
