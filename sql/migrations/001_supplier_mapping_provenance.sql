/* Keep the invoice that first established each learned supplier SKU mapping. */

IF COL_LENGTH(N'dbo.SupplierProductCodes', N'SourceInvoiceId') IS NULL
BEGIN
    ALTER TABLE dbo.SupplierProductCodes
        ADD SourceInvoiceId BIGINT NOT NULL;
END;
GO

IF NOT EXISTS
(
    SELECT 1
    FROM sys.foreign_keys
    WHERE name = N'FK_SupplierProductCodes_SourceInvoice'
)
BEGIN
    ALTER TABLE dbo.SupplierProductCodes
        ADD CONSTRAINT FK_SupplierProductCodes_SourceInvoice
        FOREIGN KEY (SourceInvoiceId) REFERENCES dbo.Invoices (InvoiceId);
END;
GO
