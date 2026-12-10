package com.example.rag.chat.rag;

import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.ai.document.Document;

import static org.assertj.core.api.Assertions.assertThat;

class PgHybridSearchTest {
    @Test
    void segmentsChineseAndTreatsSearchSyntaxAsText() {
        assertThat(PgHybridSearch.termQuery("库存预警 & (SKU) | the 85123A"))
            .isEqualTo("库存 | 存预 | 预警 | sku | 85123a");
        assertThat(PgHybridSearch.termQuery("!?")).isEmpty();
    }

    @Test
    void combinesRanksKeepingVectorMetadataForSharedCandidate() {
        var vectorOnly = Document.builder().id("first").text("outer").build();
        var shared = Document.builder().id("shared").text("vector copy").score(.75).build();
        var keywordCopy = Document.builder().id("shared").text("keyword copy").build();
        var other = Document.builder().id("other").text("other").build();
        assertThat(PgHybridSearch.reciprocalRank(List.of(vectorOnly, shared), List.of(keywordCopy, other)))
            .containsExactly(shared, vectorOnly, other);
    }
}
