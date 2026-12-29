package com.cup.aiops.common;

import java.util.List;

public class AuthContext {

    public record LoginUser(Long userId, String username, String realName, List<String> roles,
                            Long tenantId, String tenantCode, String tenantName) {
        public boolean hasRole(String role) {
            return roles != null && roles.contains(role);
        }

        public boolean hasAnyRole(String... targets) {
            if (roles == null || targets == null) {
                return false;
            }
            for (String t : targets) {
                if (roles.contains(t)) {
                    return true;
                }
            }
            return false;
        }
    }

    private static final ThreadLocal<LoginUser> HOLDER = new ThreadLocal<>();

    public static void set(LoginUser user) {
        HOLDER.set(user);
    }

    public static LoginUser get() {
        return HOLDER.get();
    }

    public static Long userId() {
        LoginUser u = HOLDER.get();
        return u == null ? null : u.userId();
    }

    public static void clear() {
        HOLDER.remove();
    }
}