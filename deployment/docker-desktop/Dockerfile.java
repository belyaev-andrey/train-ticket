FROM eclipse-temurin:8-jre
ENV TZ=Asia/Shanghai
WORKDIR /app
COPY target/*-1.0.jar app.jar
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
