package consignprice.init;

import consignprice.entity.ConsignPrice;
import consignprice.service.ConsignPriceService;
import edu.fudan.common.util.Response;
import org.junit.Before;
import org.junit.Test;
import org.mockito.ArgumentCaptor;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.MockitoAnnotations;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNotNull;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.isNull;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

public class InitDataTest {
    @Mock
    private ConsignPriceService service;

    @InjectMocks
    private InitData initializer;

    @Before
    public void setUp() {
        MockitoAnnotations.initMocks(this);
    }

    @Test
    public void seedsDefaultsOnlyOnFirstStartup() throws Exception {
        ConsignPrice persisted = new ConsignPrice();
        when(service.getPriceConfig(null)).thenReturn(
                new Response<>(1, "Success", null),
                new Response<>(1, "Success", persisted));

        initializer.run();
        initializer.run();

        ArgumentCaptor<ConsignPrice> seed = ArgumentCaptor.forClass(ConsignPrice.class);
        verify(service).createAndModifyPrice(seed.capture(), isNull());
        assertNotNull(seed.getValue().getId());
        assertEquals(0, seed.getValue().getIndex());
        assertEquals(8, seed.getValue().getInitialPrice(), 0);
    }

    @Test
    public void preservesCustomizedPriceOnRestart() throws Exception {
        ConsignPrice customized = new ConsignPrice();
        customized.setInitialPrice(42);
        when(service.getPriceConfig(null)).thenReturn(new Response<>(1, "Success", customized));

        initializer.run();

        verify(service, never()).createAndModifyPrice(any(ConsignPrice.class), isNull());
        assertEquals(42, customized.getInitialPrice(), 0);
    }
}
