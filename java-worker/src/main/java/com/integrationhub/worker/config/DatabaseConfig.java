package com.integrationhub.worker.config;

import com.zaxxer.hikari.HikariConfig;
import com.zaxxer.hikari.HikariDataSource;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import javax.sql.DataSource;
import java.net.URI;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;

@Configuration
public class DatabaseConfig {
    @Bean
    DataSource dataSource(WorkerSettings settings) {
        HikariConfig config = new HikariConfig();
        config.setPoolName("integrationhub-java-worker");
        config.setMaximumPoolSize(5);
        config.setMinimumIdle(1);
        config.setConnectionTimeout(5000);
        config.setValidationTimeout(3000);
        applyDatabaseUrl(config, settings.databaseUrl());
        return new HikariDataSource(config);
    }

    @Bean
    JdbcTemplate jdbcTemplate(DataSource dataSource) {
        return new JdbcTemplate(dataSource);
    }

    @Bean
    PlatformTransactionManager transactionManager(DataSource dataSource) {
        return new DataSourceTransactionManager(dataSource);
    }

    @Bean
    TransactionTemplate transactionTemplate(PlatformTransactionManager transactionManager) {
        return new TransactionTemplate(transactionManager);
    }

    private static void applyDatabaseUrl(HikariConfig config, String databaseUrl) {
        if (databaseUrl == null || databaseUrl.isBlank()) {
            config.setJdbcUrl("jdbc:postgresql://localhost:5432/integrationhub");
            return;
        }
        if (databaseUrl.startsWith("jdbc:postgresql://")) {
            config.setJdbcUrl(databaseUrl);
            return;
        }
        URI uri = URI.create(databaseUrl);
        if (!"postgres".equals(uri.getScheme()) && !"postgresql".equals(uri.getScheme())) {
            throw new IllegalArgumentException("DATABASE_URL must be a PostgreSQL connection URL.");
        }
        if (uri.getHost() == null || uri.getRawPath() == null || uri.getRawPath().length() < 2) {
            throw new IllegalArgumentException("DATABASE_URL is missing its host or database name.");
        }

        String host = uri.getHost();
        if (host.contains(":")) {
            host = "[" + host + "]";
        }
        int port = uri.getPort() > 0 ? uri.getPort() : 5432;
        String database = uri.getRawPath().substring(1);
        StringBuilder jdbcUrl = new StringBuilder("jdbc:postgresql://")
                .append(host).append(':').append(port).append('/').append(database);
        if (uri.getRawQuery() != null && !uri.getRawQuery().isBlank()) {
            jdbcUrl.append('?').append(uri.getRawQuery());
        }
        config.setJdbcUrl(jdbcUrl.toString());

        String userInfo = uri.getRawUserInfo();
        if (userInfo != null) {
            String[] credentials = userInfo.split(":", 2);
            config.setUsername(decode(credentials[0]));
            if (credentials.length == 2) {
                config.setPassword(decode(credentials[1]));
            }
        }
    }

    private static String decode(String raw) {
        return URLDecoder.decode(raw.replace("+", "%2B"), StandardCharsets.UTF_8);
    }
}
