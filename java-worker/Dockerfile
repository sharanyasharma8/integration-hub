FROM maven:3.9.11-eclipse-temurin-21-alpine AS builder
WORKDIR /build
COPY pom.xml .
COPY src ./src
RUN mvn --batch-mode --no-transfer-progress -DskipTests package

FROM eclipse-temurin:21-jre-alpine AS runtime
RUN addgroup -S worker && adduser -S worker -G worker
WORKDIR /app
COPY --from=builder --chown=worker:worker /build/target/delivery-worker-0.1.0-SNAPSHOT.jar /app/worker.jar
USER worker
ENTRYPOINT ["java", "-XX:MaxRAMPercentage=70.0", "-jar", "/app/worker.jar"]
