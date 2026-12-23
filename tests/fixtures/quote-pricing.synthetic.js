// Invented prices for browser tests only. Never use this file as a customer tariff.
const seaTruckPrice = { RDU4: 111.11, AVP1: 222.22 };

const expressPricing = {
    updatedAt: '2000-01-01',
    渠道: {
        weightBreaks: [1],
        zipGroups: [{ label: '测试邮区', prefixes: ['1'] }],
        channels: {
            美森加班: { prices: { 华东: { 测试邮区: [123.45] }, 华南: { 测试邮区: [234.56] } } },
            普船: { prices: { 华东: { 测试邮区: [345.67] }, 华南: { 测试邮区: [456.78] } } },
        },
    },
};
