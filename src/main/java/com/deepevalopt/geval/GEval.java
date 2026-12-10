package com.deepevalopt.geval;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;

/**
 * G-Eval 引擎：用 LLM + logprobs 概率归一化打分（原理见 ch02 §2.3）。
 * <p>
 * 为什么用 {@link HttpClient} 手搓 JSON，而不引 LangChain4j？
 * 因为 logprobs/top_logprobs 是底层字段，LangChain4j 的封装会屏蔽掉，直接 HttpClient + Jackson
 * 最透明、可控——这是本项目刻意不引 LLM 框架的原因。
 * <p>
 * 端点必须是 Ollama 的 /v1/chat/completions（OpenAI 兼容），原生 /api/chat 不返回 logprobs。
 */
public class GEval {
    private final HttpClient client = HttpClient.newHttpClient();
    private final ObjectMapper mapper = new ObjectMapper();
    private final String baseURL, apiKey, model;

    public GEval(String baseURL, String apiKey, String model) {
        this.baseURL = baseURL;
        this.apiKey = apiKey;
        this.model = model;
    }

    /**
     * 给 content 按 criteria 打分（1-5 概率归一化到 0~1）。
     * @return [score(0~1), method] method: 1=G-Eval概率归一化, 0=降级直接取分
     */
    public double[] score(String content, String criteria) throws Exception {
        ObjectNode req = mapper.createObjectNode();
        req.put("model", model);
        ArrayNode messages = req.putArray("messages");
        ObjectNode msg = messages.addObject();
        msg.put("role", "user");
        msg.put("content", buildPrompt(content, criteria));
        req.put("logprobs", true);   // 关键：开 logprobs
        req.put("top_logprobs", 5);
        req.put("max_tokens", 5);
        req.put("temperature", 0);

        HttpRequest httpReq = HttpRequest.newBuilder()
                .uri(URI.create(baseURL + "/chat/completions"))
                .header("Content-Type", "application/json")
                .header("Authorization", "Bearer " + apiKey)
                .POST(HttpRequest.BodyPublishers.ofString(mapper.writeValueAsString(req)))
                .build();

        HttpResponse<String> resp = client.send(httpReq, HttpResponse.BodyHandlers.ofString());
        JsonNode choice = mapper.readTree(resp.body()).path("choices").get(0);

        // 尝试 G-Eval 概率归一化。JSON 路径：choices[0].logprobs.content[0].top_logprobs
        // content[0] 是第一个 token（即分值），它的 top_logprobs 是该位置的候选 token 及 logprob。
        JsonNode content0 = choice.path("logprobs").path("content");
        if (content0.isArray() && content0.size() > 0) {
            JsonNode topLP = content0.get(0).path("top_logprobs");
            if (topLP.isArray() && topLP.size() > 0) {
                // 遍历候选，只保留 1-5 分值 token，按概率加权。
                // 例：top_logprobs={4:0.67, 5:0.30, 3:0.03}
                //     weighted=0.67*4+0.30*5+0.03*3=4.27, sum=1.00, score=(4.27/1.00)/5=0.854
                double sum = 0, weighted = 0;
                for (JsonNode lp : topLP) {
                    int n = parseScore(lp.path("token").asText().trim());
                    if (n == 0) continue;
                    double prob = Math.exp(lp.path("logprob").asDouble()); // logprob=ln(概率)，exp 还原成 0~1
                    sum += prob;
                    weighted += prob * n;
                }
                if (sum > 0) {
                    return new double[]{(weighted / sum) / 5.0, 1}; // [score, method=1 G-Eval]
                }
            }
        }
        // 降级：logprobs 不可用时（老 Ollama/端点不支持），从返回文本抠 1-5 数字。精度不如概率归一化，但功能不中断。
        String text = choice.path("message").path("content").asText();
        for (char c : text.toCharArray()) {
            if (c >= '1' && c <= '5') {
                return new double[]{(c - '0') / 5.0, 0};
            }
        }
        return new double[]{0, 0};
    }

    /** 把分值 token 转成数字（只认 1-5），非分值 token 返回 0（会被跳过） */
    private int parseScore(String tok) {
        try {
            int n = Integer.parseInt(tok);
            return (n >= 1 && n <= 5) ? n : 0;
        } catch (NumberFormatException e) {
            return 0;
        }
    }

    /** 构造打分 Prompt：强制 LLM 只输出单个 1-5 数字 */
    private String buildPrompt(String content, String criteria) {
        return "你是评测员。请给回答的【" + criteria + "】打分（1-5 分）。\n\n回答：" + content
                + "\n\n评分标准：5=优秀 4=良好 3=一般 2=较差 1=很差\n只输出一个数字（1/2/3/4/5），不要其他内容。";
    }

    /** 通用 LLM 调用，返回文本（不开 logprobs，用于 claim 提取/验证等） */
    public String chat(String prompt) throws Exception {
        ObjectNode req = mapper.createObjectNode();
        req.put("model", model);
        ArrayNode messages = req.putArray("messages");
        ObjectNode msg = messages.addObject();
        msg.put("role", "user");
        msg.put("content", prompt);
        req.put("temperature", 0);
        HttpRequest httpReq = HttpRequest.newBuilder()
                .uri(URI.create(baseURL + "/chat/completions"))
                .header("Content-Type", "application/json")
                .header("Authorization", "Bearer " + apiKey)
                .POST(HttpRequest.BodyPublishers.ofString(mapper.writeValueAsString(req)))
                .build();
        HttpResponse<String> resp = client.send(httpReq, HttpResponse.BodyHandlers.ofString());
        return mapper.readTree(resp.body()).path("choices").get(0).path("message").path("content").asText();
    }
}
