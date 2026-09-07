FROM node:20-alpine

WORKDIR /app

COPY package.json package-lock.json* ./
RUN npm ci

COPY . .

# Next inlines NEXT_PUBLIC_* into the browser bundle at build time, so this has
# to be a build argument. Passing it through `environment:` in Compose sets it
# for the running container only, which the already-built bundle never reads:
# the site would render server-side and every browser request would then go to
# the visitor's own localhost.
ARG NEXT_PUBLIC_API_URL=http://localhost:8000
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL

RUN npm run build

EXPOSE 3000

CMD ["npm", "run", "start"]
