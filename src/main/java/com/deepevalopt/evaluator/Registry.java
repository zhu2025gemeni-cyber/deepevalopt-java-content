package com.deepevalopt.evaluator;

import java.util.*;

/** 注册中心 */
public class Registry {
    private final Map<String, Evaluator> map = new LinkedHashMap<>();
    public void register(Evaluator e) { map.put(e.name(), e); }
    public Collection<Evaluator> all() { return map.values(); }
}
