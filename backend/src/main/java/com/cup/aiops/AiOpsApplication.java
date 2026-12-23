package com.cup.aiops;

import org.mybatis.spring.annotation.MapperScan;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.scheduling.annotation.EnableScheduling;

@SpringBootApplication
@EnableScheduling
@MapperScan("com.cup.aiops.mapper")
public class AiOpsApplication {
    public static void main(String[] args) {
        SpringApplication.run(AiOpsApplication.class, args);
    }
}