FROM maven:3.9.11-eclipse-temurin-21-alpine AS build
WORKDIR /workspace
COPY . .
RUN mvn -B -ntp -f java-worker/pom.xml -DskipTests package

FROM eclipse-temurin:21-jre-alpine AS runtime
RUN addgroup -S worker && adduser -S worker -G worker
WORKDIR /app
COPY --from=build --chown=worker:worker /workspace/java-worker/target/integrationhub-java-worker-1.0.0.jar /app/worker.jar
USER worker:worker
ENV WORKER_ENABLED=false
ENTRYPOINT ["java", "-XX:MaxRAMPercentage=75.0", "-jar", "/app/worker.jar"]
