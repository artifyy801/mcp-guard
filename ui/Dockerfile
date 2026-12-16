FROM node:20-alpine

WORKDIR /app
COPY package.json ./
RUN npm install

COPY . .
ARG NEXT_PUBLIC_GATEWAY_URL=http://localhost:8080
ENV NEXT_PUBLIC_GATEWAY_URL=${NEXT_PUBLIC_GATEWAY_URL}
RUN npm run build

EXPOSE 3000
CMD ["npm", "run", "start"]
