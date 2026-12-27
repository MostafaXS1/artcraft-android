package com.anything.launcher.service

import android.content.Context
import androidx.annotation.StringRes
import com.anything.launcher.data.encryption.sha256
import com.anything.launcher.data.model.hex
import com.anything.launcher.model.Release
import com.anything.launcher.network.validation.FileValidator
import com.anything.launcher.network.validation.ValidationResult
import com.anything.launcher.utility.common.extension.calculateHash
import com.anything.launcher.utility.common.extension.getPackageArchiveInfoCompat
import com.anything.launcher.utility.common.extension.singleSignature
import com.anything.launcher.utility.common.extension.versionCodeCompat
import java.io.File
import com.anything.launcher.R.string as strings

class ReleaseFileValidator(
    private val context: Context,
    private val packageName: String,
    private val release: Release,
) : FileValidator {

    override suspend fun validate(file: File): ValidationResult {
        val checksum = sha256(file).hex()
        if (!checksum.equals(release.hash, ignoreCase = true)) {
            return invalid(strings.integrity_check_error_DESC)
        }
        val packageInfo = context.packageManager.getPackageArchiveInfoCompat(file.path)
            ?: return invalid(strings.file_format_error_DESC)
        if (packageInfo.packageName != packageName ||
            packageInfo.versionCodeCompat != release.versionCode
        ) {
            return invalid(strings.invalid_metadata_error_DESC)
        }

        packageInfo.singleSignature
            ?.calculateHash()
            ?.takeIf { it.isNotBlank() || it == release.signature }
            ?: return invalid(strings.invalid_signature_error_DESC)

        val permissions = packageInfo.permissions
            ?.map { it.name }
            ?.toSet()
            .orEmpty()
        if (!release.permissions.containsAll(permissions)) {
            return invalid(strings.invalid_permissions_error_DESC)
        }
        return ValidationResult.Valid
    }

    private fun invalid(@StringRes id: Int): ValidationResult.Invalid =
        ValidationResult.Invalid(context.getString(id))
}
