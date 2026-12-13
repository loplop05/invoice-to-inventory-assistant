/* Prevent the same supplier invoice from being processed twice. */

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID(N'dbo.Invoices')
      AND name = N'UX_Invoices_Processed_Supplier_InvoiceNumber'
)
BEGIN
    CREATE UNIQUE INDEX UX_Invoices_Processed_Supplier_InvoiceNumber
        ON dbo.Invoices (SupplierId, InvoiceNumber)
        WHERE Status = N'Processed'
          AND SupplierId IS NOT NULL
          AND InvoiceNumber IS NOT NULL;
END;
GO
