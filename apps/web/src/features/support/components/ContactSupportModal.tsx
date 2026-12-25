"use client";

import {
  Input,
  Label,
  ListBox,
  Modal,
  Select,
  TextArea,
  TextField,
} from "@heroui/react";
import { Cancel01Icon, Upload01Icon } from "@icons";
import Image from "next/image";
import { useEffect, useRef, useState } from "react";
import { Press } from "@/components/card-kit/press";
import { modalVariants } from "@/components/shared/controlVariants";
import { fieldVariants } from "@/components/shared/fieldVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { GaiaListBoxItem } from "@/components/shared/GaiaListBoxItem";
import { GaiaSelectValue } from "@/components/shared/GaiaSelectValue";
import { useDeployment } from "@/features/settings/hooks/useSetupStatus";
import { toast } from "@/lib/toast";
import {
  ALLOWED_FILE_TYPES,
  FORM_VALIDATION,
  SUPPORT_REQUEST_TYPE_LABELS,
  SUPPORT_REQUEST_TYPES,
} from "../constants/supportConstants";
import { useContactSupport } from "../hooks/useContactSupport";
import { SelfHostedSupportNotice } from "./SelfHostedSupportNotice";

const validateFile = (file: File): boolean => {
  // Check file type - only images allowed
  if (
    !ALLOWED_FILE_TYPES.includes(
      file.type as (typeof ALLOWED_FILE_TYPES)[number],
    )
  ) {
    toast.error(
      `Only image files are supported. Please use: JPG, PNG, or WebP`,
    );
    return false;
  }

  // Check file size
  if (file.size > FORM_VALIDATION.MAX_FILE_SIZE) {
    toast.error(
      `Image size too large. Maximum size is ${FORM_VALIDATION.MAX_FILE_SIZE / (1024 * 1024)}MB`,
    );
    return false;
  }

  return true;
};

const formatFileSize = (bytes: number): string => {
  if (bytes === 0) return "0 Bytes";
  const k = 1024;
  const sizes = ["Bytes", "KB", "MB", "GB"];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return `${Number.parseFloat((bytes / k ** i).toFixed(2))} ${sizes[i]}`;
};

/**
 * Thumbnail for one attached image. Owns its object URL lifecycle: the URL is
 * created per file and revoked when the file is replaced or removed.
 */
function AttachmentPreview({ file }: Readonly<{ file: File }>) {
  const [url, setUrl] = useState<string | null>(null);

  useEffect(() => {
    const objectUrl = URL.createObjectURL(file);
    setUrl(objectUrl);
    return () => URL.revokeObjectURL(objectUrl);
  }, [file]);

  return (
    <div className="aspect-square">
      {url && (
        <Image
          src={url}
          alt={file.name}
          fill
          sizes="120px"
          className="object-cover transition-transform group-hover:scale-105"
        />
      )}
    </div>
  );
}

interface ContactSupportModalProps {
  isOpen: boolean;
  onOpenChange: () => void;
  initialValues?: {
    type?: string;
    title?: string;
    description?: string;
  };
}

export default function ContactSupportModal(props: ContactSupportModalProps) {
  return useDeployment().gaia_support ? (
    <SupportRequestModal {...props} />
  ) : (
    <SelfHostedSupportModal
      isOpen={props.isOpen}
      onOpenChange={props.onOpenChange}
    />
  );
}

function SelfHostedSupportModal({
  isOpen,
  onOpenChange,
}: Readonly<Pick<ContactSupportModalProps, "isOpen" | "onOpenChange">>) {
  return (
    <Modal isOpen={isOpen} onOpenChange={onOpenChange}>
      <Modal.Backdrop variant="blur">
        <Modal.Container>
          <Modal.Dialog>
            <Modal.CloseTrigger aria-label="Close" />
            <Modal.Header>
              <Modal.Heading>Get in Touch</Modal.Heading>
            </Modal.Header>
            <Modal.Body>
              <SelfHostedSupportNotice />
            </Modal.Body>
            <Modal.Footer>
              <GaiaButton variant="ghost" onPress={onOpenChange}>
                Close
              </GaiaButton>
            </Modal.Footer>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}

function SupportRequestModal({
  isOpen,
  onOpenChange,
  initialValues,
}: Readonly<ContactSupportModalProps>) {
  const {
    formData,
    isSubmitting,
    isFormValid,
    handleInputChange,
    handleFileChange,
    removeFile,
    submitRequest,
    resetForm,
  } = useContactSupport(initialValues);

  const fileInputRef = useRef<HTMLInputElement>(null);
  const [dragActive, setDragActive] = useState(false);

  const handleFiles = (files: FileList | null) => {
    if (!files) return;

    const currentAttachments = formData.attachments.length;
    const newFiles = Array.from(files);

    // Check total attachment limit
    if (
      currentAttachments + newFiles.length >
      FORM_VALIDATION.MAX_ATTACHMENTS
    ) {
      toast.error(`Maximum ${FORM_VALIDATION.MAX_ATTACHMENTS} images allowed`);
      return;
    }

    // Validate each file
    const validFiles = newFiles.filter(validateFile);

    if (validFiles.length > 0) {
      handleFileChange([...formData.attachments, ...validFiles]);
    }
  };

  const handleDrag = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if (e.type === "dragenter" || e.type === "dragover") {
      setDragActive(true);
    } else if (e.type === "dragleave") {
      setDragActive(false);
    }
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setDragActive(false);
    handleFiles(e.dataTransfer.files);
  };

  const handleFileInputChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    handleFiles(e.target.files);
    // Reset input value to allow selecting the same file again
    e.target.value = "";
  };

  const handleSubmit = async () => {
    const success = await submitRequest();
    if (success) {
      onOpenChange();
    }
  };

  const handleClose = () => {
    resetForm();
    onOpenChange();
  };

  return (
    <Modal
      isOpen={isOpen}
      onOpenChange={(open) => {
        if (!open) onOpenChange();
      }}
    >
      <Modal.Backdrop isDismissable={false}>
        <Modal.Container>
          <Modal.Dialog
            className={modalVariants({ size: "2xl", className: "max-w-2xl" })}
          >
            <Modal.Header className="flex flex-col gap-1">
              <Modal.Heading>Get in Touch</Modal.Heading>
            </Modal.Header>

            <Modal.Body className="gap-4">
              <Select
                className={fieldVariants({ labelPlacement: "inside" })}
                selectedKey={formData.type ? formData.type : null}
                onSelectionChange={(key) => {
                  const selectedKey = key as string;
                  handleInputChange("type", selectedKey);
                }}
                isRequired
              >
                <Label>Request Type</Label>
                <Select.Trigger>
                  <GaiaSelectValue>
                    {({ isPlaceholder, selectedText }) =>
                      isPlaceholder ? "Select a request type" : selectedText
                    }
                  </GaiaSelectValue>
                  <Select.Indicator />
                </Select.Trigger>
                <Select.Popover>
                  <ListBox>
                    <GaiaListBoxItem
                      id={SUPPORT_REQUEST_TYPES.SUPPORT}
                      textValue={
                        SUPPORT_REQUEST_TYPE_LABELS[
                          SUPPORT_REQUEST_TYPES.SUPPORT
                        ]
                      }
                    />
                    <GaiaListBoxItem
                      id={SUPPORT_REQUEST_TYPES.FEATURE}
                      textValue={
                        SUPPORT_REQUEST_TYPE_LABELS[
                          SUPPORT_REQUEST_TYPES.FEATURE
                        ]
                      }
                    />
                  </ListBox>
                </Select.Popover>
              </Select>

              <TextField
                className={fieldVariants({ labelPlacement: "inside" })}
                value={formData.title}
                onChange={(value) => handleInputChange("title", value)}
                isRequired
              >
                <Label>Title</Label>
                <Input
                  placeholder="Brief description of your request"
                  maxLength={FORM_VALIDATION.MAX_TITLE_LENGTH}
                />
              </TextField>

              <TextField
                className={fieldVariants({ labelPlacement: "inside" })}
                value={formData.description}
                onChange={(value) => handleInputChange("description", value)}
                isRequired
              >
                <Label>Description</Label>
                <TextArea
                  placeholder="Please provide detailed information about your request..."
                  rows={4}
                  maxLength={FORM_VALIDATION.MAX_DESCRIPTION_LENGTH}
                />
              </TextField>

              {/* File Upload01Icon Section */}
              <div className="space-y-3">
                {/* Upload01Icon Area - Entire area is clickable */}
                <input
                  ref={fileInputRef}
                  type="file"
                  multiple
                  accept={ALLOWED_FILE_TYPES.join(",")}
                  onChange={handleFileInputChange}
                  className="hidden"
                  aria-hidden
                  tabIndex={-1}
                />
                <Press
                  className={`w-full cursor-pointer rounded-2xl border-2 border-dashed p-5 text-center transition-all duration-200 ${dragActive ? "scale-102 border-accent bg-accent-soft" : "hover:bg-card-hover border-line-strong bg-card hover:border-accent"}`}
                  onDragEnter={handleDrag}
                  onDragLeave={handleDrag}
                  onDragOver={handleDrag}
                  onDrop={handleDrop}
                  onPress={() => fileInputRef.current?.click()}
                >
                  <div className="flex flex-col items-center space-y-2">
                    <div
                      className={`rounded-full p-4 ${dragActive ? "bg-accent-soft" : "bg-control"} transition-colors`}
                    >
                      <Upload01Icon
                        className={`h-8 w-8 ${dragActive ? "text-accent" : "text-ink-muted"} transition-colors`}
                      />
                    </div>

                    <div className="space-y-1">
                      <p
                        className={`font-medium ${dragActive ? "text-accent" : "text-ink"} transition-colors`}
                      >
                        {dragActive
                          ? "Drop your images here"
                          : "Upload Images (Optional)"}
                      </p>
                      <p className="text-sm text-ink-muted">
                        {dragActive
                          ? "Release to upload"
                          : "Click here or drag & drop your images"}
                      </p>
                    </div>

                    <div className="flex flex-wrap items-center justify-center gap-2 text-xs text-ink-muted">
                      <span className="rounded-full bg-control px-3 py-1">
                        Max {FORM_VALIDATION.MAX_ATTACHMENTS} images
                      </span>
                      <span className="rounded-full bg-control px-3 py-1">
                        Up to {FORM_VALIDATION.MAX_FILE_SIZE / (1024 * 1024)}MB
                        each
                      </span>
                      <span className="rounded-full bg-control px-3 py-1">
                        JPG, PNG, WebP
                      </span>
                    </div>
                  </div>
                </Press>

                {/* File List */}
                {formData.attachments.length > 0 && (
                  <div className="space-y-3">
                    <p className="text-sm font-medium text-ink-body">
                      Attached Images ({formData.attachments.length}/
                      {FORM_VALIDATION.MAX_ATTACHMENTS})
                    </p>
                    <div className="grid grid-cols-5 gap-3">
                      {formData.attachments.map((file, index) => (
                        <div
                          key={file.name + file.size}
                          className="group relative overflow-hidden rounded-xl bg-card"
                        >
                          <AttachmentPreview file={file} />

                          {/* Overlay with file info */}
                          <div className="on-media absolute inset-0 bg-gradient-to-t from-scrim/80 via-transparent to-transparent opacity-0 transition-opacity group-hover:opacity-100">
                            <div className="absolute right-2 bottom-2 left-2">
                              <p className="truncate text-xs font-medium text-ink-strong">
                                {file.name}
                              </p>
                              <p className="text-xs text-ink-body">
                                {formatFileSize(file.size)}
                              </p>
                            </div>
                          </div>

                          {/* Remove button */}
                          <GaiaButton
                            isIconOnly
                            size="sm"
                            shape="pill"
                            variant="scrim"
                            onPress={() => removeFile(index)}
                            aria-label={`Remove ${file.name}`}
                            className="absolute top-1 right-1 opacity-0 transition-opacity group-hover:opacity-100 focus-visible:opacity-100"
                          >
                            <Cancel01Icon className="size-3" />
                          </GaiaButton>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            </Modal.Body>
            <Modal.Footer>
              <GaiaButton variant="ghost" onPress={handleClose}>
                Cancel
              </GaiaButton>
              <GaiaButton
                onPress={handleSubmit}
                isPending={isSubmitting}
                isDisabled={!isFormValid}
                variant="primary"
              >
                Submit Request
              </GaiaButton>
            </Modal.Footer>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}
