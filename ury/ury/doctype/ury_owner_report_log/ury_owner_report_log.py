from frappe.model.document import Document


class URYOwnerReportLog(Document):
	"""One row for each business day and destination: the record that keeps a day from being sent twice."""
