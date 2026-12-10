# ---- 构建阶段 ----
FROM python:3.12-slim AS embedding
WORKDIR /assets
COPY scripts/fetch_embedding_model.py ./fetch_embedding_model.py
RUN python fetch_embedding_model.py --directory /assets/embedding

FROM maven:3.9-eclipse-temurin-17 AS builder

WORKDIR /build

COPY deploy/settings.xml /root/.m2/settings.xml
COPY pom.xml ./
RUN mvn dependency:go-offline -B

COPY src/ src/
COPY --from=embedding /assets/embedding/ src/main/resources/models/embedding/
RUN mvn package -DskipTests -B

# ---- 运行阶段 ----
FROM eclipse-temurin:17-jre

WORKDIR /app
COPY --from=builder /build/target/*.jar app.jar

EXPOSE 8080

ENTRYPOINT ["java", "-jar", "app.jar"]
