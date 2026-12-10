package com.example.rag.retail;

import java.time.LocalDate;
import org.junit.jupiter.api.Test;
import org.springframework.web.server.ResponseStatusException;

import static com.example.rag.retail.RetailAccess.Role.*;
import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.*;

class RetailServiceTest {
    private final RetailAccess access = mock(RetailAccess.class);
    private final RetailRepository repository = mock(RetailRepository.class);
    private final RetailService service = new RetailService(access, repository, mock(RetailProductCache.class), mock(RetailTelemetry.class));

    @Test
    void warehouseScopeStopsQueryAndRecordsDenial() {
        var warehouse = new RetailAccess.Actor("warehouse", "ENT001", "w1", "WARE", WAREHOUSE, 1, true);
        when(access.require(ADMIN, WAREHOUSE)).thenReturn(warehouse);
        assertThatThrownBy(() -> service.inventory(2, "85123A", false, 1))
            .isInstanceOfSatisfying(ResponseStatusException.class, ex -> assertThat(ex.getStatusCode().value()).isEqualTo(403));
        verify(access).denied(warehouse, "warehouse_scope", "2");
        verifyNoInteractions(repository);
    }

    @Test
    void malformedToolSkuAndReversedDateRangeCannotReachDatabase() {
        assertThatThrownBy(() -> RetailService.sku("85123A'")).isInstanceOf(ResponseStatusException.class);
        assertThatThrownBy(() -> service.sales(LocalDate.of(2011, 1, 2), LocalDate.of(2011, 1, 1)))
            .isInstanceOf(ResponseStatusException.class);
        verifyNoInteractions(repository);
    }
}
