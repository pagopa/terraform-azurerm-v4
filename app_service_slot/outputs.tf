output "id" {
  value = azurerm_linux_web_app_slot.this.id
}

output "name" {
  value = azurerm_linux_web_app_slot.this.name
}

output "default_site_hostname" {
  value = azurerm_linux_web_app_slot.this.default_hostname
}

output "principal_id" {
  value = var.system_identity_enabled ? azurerm_linux_web_app_slot.this.identity[0].principal_id : null
}

output "user_identity_principal" {
  value       = length(var.user_identity_ids) > 0 ? azurerm_linux_web_app_slot.this.identity[0].identity_ids : null
  description = "A list of User Assigned Managed Identity IDs assigned to this App Service Slot."
}
