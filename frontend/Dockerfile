FROM node:20-alpine AS builder

WORKDIR /app

COPY package.json package-lock.json* ./
RUN npm ci

COPY . .

# Next inlines NEXT_PUBLIC_* into the browser bundle at build time, so this has
# to be a build argument. Passing it through `environment:` in Compose sets it
# for the running container only, which the already-built bundle never reads:
# the site would render server-side and every browser request would then go to
# the visitor's own localhost. Empty on purpose: the bundle then asks the
# origin the visitor already has open. Set it only for an API that genuinely
# lives on another origin.
ARG NEXT_PUBLIC_API_URL=
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL

# Public site and legal contact details are referenced by client-visible
# components and therefore need to be available while Next.js builds the app.
ARG NEXT_PUBLIC_SITE_URL=https://mangalibre.com
ENV NEXT_PUBLIC_SITE_URL=$NEXT_PUBLIC_SITE_URL

ARG NEXT_PUBLIC_LEGAL_EMAIL=legal@mangalibre.com
ENV NEXT_PUBLIC_LEGAL_EMAIL=$NEXT_PUBLIC_LEGAL_EMAIL

# Public community link displayed in the footer. An empty value hides it.
ARG NEXT_PUBLIC_TELEGRAM_URL=
ENV NEXT_PUBLIC_TELEGRAM_URL=$NEXT_PUBLIC_TELEGRAM_URL

# Optional GA4 web stream. Both values are baked into the browser bundle;
# analytics stays off unless a production deployment enables it explicitly.
ARG NEXT_PUBLIC_GA_MEASUREMENT_ID=
ENV NEXT_PUBLIC_GA_MEASUREMENT_ID=$NEXT_PUBLIC_GA_MEASUREMENT_ID
ARG NEXT_PUBLIC_ANALYTICS_ENABLED=false
ENV NEXT_PUBLIC_ANALYTICS_ENABLED=$NEXT_PUBLIC_ANALYTICS_ENABLED

# Public seller details required in the site footer by the payment provider.
# These are publication data, not credentials. Empty name/INN hides the block.
ARG NEXT_PUBLIC_SELLER_LEGAL_NAME=
ENV NEXT_PUBLIC_SELLER_LEGAL_NAME=$NEXT_PUBLIC_SELLER_LEGAL_NAME
ARG NEXT_PUBLIC_SELLER_INN=
ENV NEXT_PUBLIC_SELLER_INN=$NEXT_PUBLIC_SELLER_INN
ARG NEXT_PUBLIC_SELLER_REGISTRATION_NUMBER=
ENV NEXT_PUBLIC_SELLER_REGISTRATION_NUMBER=$NEXT_PUBLIC_SELLER_REGISTRATION_NUMBER
ARG NEXT_PUBLIC_SELLER_LOCATION=
ENV NEXT_PUBLIC_SELLER_LOCATION=$NEXT_PUBLIC_SELLER_LOCATION
ARG NEXT_PUBLIC_SELLER_PHONE=
ENV NEXT_PUBLIC_SELLER_PHONE=$NEXT_PUBLIC_SELLER_PHONE

# Optional public support links. The provider selects which preconfigured URL
# is exposed; leaving it empty keeps the information page but disables payment.
ARG NEXT_PUBLIC_SUPPORT_PROVIDER=
ENV NEXT_PUBLIC_SUPPORT_PROVIDER=$NEXT_PUBLIC_SUPPORT_PROVIDER
ARG NEXT_PUBLIC_YOOMONEY_URL=
ENV NEXT_PUBLIC_YOOMONEY_URL=$NEXT_PUBLIC_YOOMONEY_URL
ARG NEXT_PUBLIC_BOOSTY_URL=
ENV NEXT_PUBLIC_BOOSTY_URL=$NEXT_PUBLIC_BOOSTY_URL

# Public identifier of the RTB block shown on title pages. This is not a
# credential; keeping it configurable lets a block be disabled or replaced by
# rebuilding the frontend without touching application code.
ARG NEXT_PUBLIC_YANDEX_RTB_TITLE_BLOCK_ID=
ENV NEXT_PUBLIC_YANDEX_RTB_TITLE_BLOCK_ID=$NEXT_PUBLIC_YANDEX_RTB_TITLE_BLOCK_ID
ARG NEXT_PUBLIC_YANDEX_RTB_READER_BLOCK_IDS=
ENV NEXT_PUBLIC_YANDEX_RTB_READER_BLOCK_IDS=$NEXT_PUBLIC_YANDEX_RTB_READER_BLOCK_IDS

# The /api rewrite in next.config.js is resolved into the route manifest by
# `next build`, so this one is a build argument too even though the value is
# only ever used at run time. Set for the container it runs in as well, which
# is where server-side rendering reads it.
ARG API_URL_INTERNAL=http://backend:8000
ENV API_URL_INTERNAL=$API_URL_INTERNAL

RUN npm run build

FROM node:20-alpine AS runner

WORKDIR /app

ENV NODE_ENV=production
ENV HOSTNAME=0.0.0.0
ENV PORT=3000
ENV API_URL_INTERNAL=http://backend:8000

COPY --from=builder --chown=node:node /app/public ./public
COPY --from=builder --chown=node:node /app/.next/standalone ./
COPY --from=builder --chown=node:node /app/.next/static ./.next/static

USER node

EXPOSE 3000

CMD ["node", "server.js"]
