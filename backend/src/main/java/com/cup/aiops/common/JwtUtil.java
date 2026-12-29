package com.cup.aiops.common;

import io.jsonwebtoken.Claims;
import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.security.Keys;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import javax.crypto.SecretKey;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Date;
import java.util.List;

@Component
public class JwtUtil {

    private final SecretKey key;
    private final long expireMillis;

    public JwtUtil(@Value("${app.jwt.secret}") String secret,
                   @Value("${app.jwt.expire-hours:24}") long expireHours) {
        this.key = Keys.hmacShaKeyFor(secret.getBytes(StandardCharsets.UTF_8));
        this.expireMillis = expireHours * 3600_000L;
    }

    public String generate(AuthContext.LoginUser user) {
        Date now = new Date();
        return Jwts.builder()
                .subject(String.valueOf(user.userId()))
                .claim("username", user.username())
                .claim("realName", user.realName())
                .claim("roles", String.join(",", user.roles()))
                .claim("tenantId", user.tenantId() == null ? TenantContext.DEFAULT_TENANT_ID : user.tenantId())
                .claim("tenantCode", user.tenantCode() == null ? "default" : user.tenantCode())
                .claim("tenantName", user.tenantName())
                .issuedAt(now)
                .expiration(new Date(now.getTime() + expireMillis))
                .signWith(key)
                .compact();
    }

    public AuthContext.LoginUser parse(String token) {
        Claims claims = Jwts.parser().verifyWith(key).build().parseSignedClaims(token).getPayload();
        Long userId = Long.valueOf(claims.getSubject());
        String username = claims.get("username", String.class);
        String realName = claims.get("realName", String.class);
        String rolesStr = claims.get("roles", String.class);
        List<String> roles = rolesStr == null || rolesStr.isBlank() ? List.of() : Arrays.asList(rolesStr.split(","));
        Long tenantId = claims.get("tenantId", Number.class) == null
                ? TenantContext.DEFAULT_TENANT_ID : claims.get("tenantId", Number.class).longValue();
        String tenantCode = claims.get("tenantCode", String.class);
        String tenantName = claims.get("tenantName", String.class);
        return new AuthContext.LoginUser(userId, username, realName, roles, tenantId, tenantCode, tenantName);
    }
}