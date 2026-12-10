package com.example.rag.chat.rag;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

import com.alibaba.fastjson2.JSON;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.ai.document.Document;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Profile;
import org.springframework.dao.DataAccessException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
@Profile("retail")
@ConditionalOnProperty(name = "app.retail.hybrid-search", havingValue = "true")
class PgHybridSearch implements ApplicationRunner {
    private static final Logger log = LoggerFactory.getLogger(PgHybridSearch.class);
    private static final Pattern WORD = Pattern.compile("[a-z0-9]+|[一-龥]+");
    private static final Set<String> STOP = Set.of("what", "the", "who", "when", "are", "and", "for", "does");
    private static final int RRF_CONSTANT = 60;

    private final JdbcTemplate pg;

    PgHybridSearch(@Qualifier("jdbcTemplate") JdbcTemplate pg) {
        this.pg = pg;
    }

    @Override
    public void run(ApplicationArguments args) {
        pg.execute("""
            CREATE OR REPLACE FUNCTION public.retail_search_terms(input text) RETURNS text
            LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
                SELECT COALESCE(string_agg(token, ' '), '') FROM (
                    SELECT word[1] AS token FROM regexp_matches(lower(input), '([a-z0-9]+)', 'g') word
                    UNION ALL
                    SELECT substring(input FROM i FOR 2)
                    FROM generate_series(1, length(input) - 1) g(i)
                    WHERE substring(input FROM i FOR 2) ~ '^[一-龥]{2}$'
                ) tokens
            $$
            """);
        pg.execute("""
            CREATE INDEX IF NOT EXISTS vector_store_retail_lexemes
            ON public.vector_store USING gin
            (to_tsvector('simple', public.retail_search_terms(content)))
            """);
        pg.execute("""
            CREATE INDEX IF NOT EXISTS vector_store_retail_scope
            ON public.vector_store ((metadata->>'ent_code'), (metadata->>'knowledge_base_id'))
            """);
    }

    List<Document> fuse(List<Document> vector, String question, String tenant, String base,
                        String source, int limit) {
        String query = termQuery(question);
        if (vector.isEmpty() || query.isEmpty()) {
            return vector;
        }
        try {
            var words = pg.query("""
                WITH q AS (SELECT to_tsquery('simple', ?) AS value)
                SELECT id, content, metadata::text
                FROM public.vector_store CROSS JOIN q
                WHERE metadata->>'ent_code'=? AND metadata->>'knowledge_base_id'=?
                  AND metadata->>?=? AND (?::text IS NULL OR metadata->>'source'=?)
                  AND to_tsvector('simple', public.retail_search_terms(content)) @@ q.value
                ORDER BY ts_rank_cd(to_tsvector('simple', public.retail_search_terms(content)), q.value) DESC, id
                LIMIT ?
                """, (rs, row) -> Document.builder().id(rs.getString(1)).text(rs.getString(2))
                    .metadata(JSON.parseObject(rs.getString(3))).score(0.0).build(),
                query, tenant, base, EmbeddingModelMetadata.METADATA_KEY, EmbeddingModelMetadata.CURRENT_MODEL_ID,
                source, source, limit);
            return reciprocalRank(vector, words);
        } catch (DataAccessException ex) {
            log.warn("Keyword retrieval unavailable; using vector results ({})", ex.getClass().getSimpleName());
            return vector;
        }
    }

    static String termQuery(String question) {
        if (question == null || question.isBlank()) {
            return "";
        }
        var matcher = WORD.matcher(question.toLowerCase(Locale.ROOT));
        var terms = new LinkedHashSet<String>();
        while (matcher.find() && terms.size() < 48) {
            String word = matcher.group();
            if (word.charAt(0) >= '一') {
                for (int i = 0; i + 1 < word.length() && terms.size() < 48; i++) {
                    terms.add(word.substring(i, i + 2));
                }
            } else if (!STOP.contains(word) && word.length() <= 36) {
                terms.add(word);
            }
        }
        return String.join(" | ", terms);
    }

    static List<Document> reciprocalRank(List<Document> vector, List<Document> keywords) {
        Map<String, Document> documents = new LinkedHashMap<>();
        Map<String, Double> score = new LinkedHashMap<>();
        for (List<Document> ranking : List.of(vector, keywords)) {
            Set<String> seen = new LinkedHashSet<>();
            for (int i = 0; i < ranking.size(); i++) {
                Document document = ranking.get(i);
                if (seen.add(document.getId())) {
                    documents.putIfAbsent(document.getId(), document);
                    score.merge(document.getId(), 1.0 / (RRF_CONSTANT + i + 1), Double::sum);
                }
            }
        }
        var keys = new ArrayList<>(documents.keySet());
        keys.sort(Comparator.comparingDouble((String key) -> score.get(key)).reversed());
        return keys.stream().map(documents::get).toList();
    }
}
