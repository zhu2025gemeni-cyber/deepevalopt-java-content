package com.deepevalopt.diagnose;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

/**
 * 容错从 LLM 文本提取 JSON 对象。
 * <p>容错：去 ```json / ``` 包裹 + 括号深度走查取首个 {...}（容忍字符串内的括号与转义）。失败返回 null。
 * <p>Stage 3 LLM 归因/精炼要求 LLM 只输出 JSON，但 LLM 常带额外文字，故需容错提取。
 */
public class JsonExtract {
    private static final ObjectMapper M = new ObjectMapper();

    /** 从文本提取首个 JSON 对象为 JsonNode；失败返回 null。 */
    public static JsonNode extractObject(String text) {
        if (text == null) return null;
        text = text.trim();
        if (text.startsWith("```json")) text = text.substring(7);
        else if (text.startsWith("```")) text = text.substring(3);
        if (text.endsWith("```")) text = text.substring(0, text.length() - 3);
        text = text.trim();

        int start = text.indexOf('{');
        if (start < 0) return null;

        // 括号深度走查：字符串字面量内不计括号，处理 \" 转义
        int depth = 0;
        boolean inStr = false, esc = false;
        for (int i = start; i < text.length(); i++) {
            char ch = text.charAt(i);
            if (esc) { esc = false; continue; }
            if (ch == '\\') { esc = true; continue; }
            if (ch == '"') { inStr = !inStr; continue; }
            if (inStr) continue;
            if (ch == '{') depth++;
            else if (ch == '}') {
                depth--;
                if (depth == 0) {
                    try { return M.readTree(text.substring(start, i + 1)); }
                    catch (Exception e) { return null; }
                }
            }
        }
        return null;
    }

    /** 取字符串字段（容错：缺失/null 返回空串）。 */
    public static String str(JsonNode obj, String key) {
        if (obj == null) return "";
        JsonNode n = obj.get(key);
        if (n == null || n.isNull()) return "";
        return n.isTextual() ? n.asText() : n.toString();
    }

    /** 取 [0,1] 浮点字段（越界/缺失返回 0）。 */
    public static double num(JsonNode obj, String key) {
        if (obj == null) return 0;
        JsonNode n = obj.get(key);
        if (n == null || n.isNull()) return 0;
        double v = n.asDouble(0);
        return v < 0 ? 0 : Math.min(v, 1.0);
    }
}
